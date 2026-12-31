"""Runs the local models: Qwen reads, Gemma checks and researches, PLaMo translates. Only one fits on the graphics card."""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HUB = "https://huggingface.co"
PORT = 8099
URL = f"http://127.0.0.1:{PORT}"
MODELS = {  # name: places to get it, best first, as (repository, file name or pattern)
    "PLaMo": [("pfnet/plamo-3-translate-8b-GGUF", "plamo-3-translate-8b-Q4_K_M.gguf")],
    "Qwen": [("unsloth/Qwen3.5-9B-GGUF", "Qwen3.5-9B-Q4_K_M.gguf")],
    "Gemma": [("google/gemma-4-12B-it-qat-q4_0-gguf", r"q4_0\.gguf$"),
              ("unsloth/gemma-4-12b-it-GGUF", r"UD-Q4_K_XL\.gguf$")],
}
THINKING_TOKENS = 1500   # after this much thinking, or this long, Gemma
THINKING_SECONDS = 150   # answers from what it has worked out so far
OUT_OF_TIME = "\n\nThat is all the time I have for thinking. I answer now, from what I have worked out.\n"
CONTEXT = {"PLaMo": 8192, "Qwen": 16384, "Gemma": 16384}
IDLE_SECONDS = 600      # free the graphics card after ten quiet minutes
SCENE_CHARACTERS = 1000  # a longer scene is cut into parts for PLaMo
SCENE_LINES = 28
TEXT_BEFORE = 2500      # Japanese characters of the text before that PLaMo sees, with their English

JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff々]")
RUBY = re.compile(r"《[^》]*》")


class EngineError(Exception):
    pass


class Stopped(Exception):
    pass


def plain(text):
    """Japanese without the 《reading》 marks."""
    return RUBY.sub("", text).replace("｜", "")


def occurring(names, text):
    """Which of these names are in the text on their own. 栗 inside 栗島 isn't, if 栗島 is a name too."""
    found = set()
    for name in sorted(names, key=len, reverse=True):
        if name and name in text:
            found.add(name)
            text = text.replace(name, "\0")
    return found


def latest(pairs):
    """The end of the text so far, [(Japanese, English)], as much of it as PLaMo sees. In whole lines."""
    room, start = TEXT_BEFORE, len(pairs)
    while start and (room := room - len(pairs[start - 1][0])) >= 0:
        start -= 1
    return pairs[start:]


def with_readings(line):
    """渉《わたる》は → [("渉", "わたる"), ("は", "")]. A line is stored with 《》 for furigana only, and ｜ where the word begins if
    that isn't plain from the kanji. books.py brings every other way of writing it into this form."""
    found, at = [], 0
    for m in re.finditer(r"(?:｜([^｜《》]+)|([\u3400-\u9fff\uf900-\ufaff々〆ヶ]+|[ァ-ヿ]+))《([^》]*)》", line):
        found += [(plain(line[at:m.start()]), ""), (m[1] or m[2], m[3])]
        at = m.end()
    return [(text, reading) for text, reading in [*found, (plain(line[at:]), "")] if text]


# ---------- model files ----------

def user_setting(name):
    """An environment variable, also when setx saved it after this terminal opened."""
    if os.environ.get(name):
        return os.environ[name]
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            pass
    return None


def cache_folder():
    for name in ("LLAMA_CACHE", "HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if user_setting(name):
            return Path(user_setting(name))
    if user_setting("HF_HOME"):
        return Path(user_setting("HF_HOME")) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def open_url(url, start=0):
    request = urllib.request.Request(url, headers={"User-Agent": "novel-translator"})
    if start:
        request.add_header("Range", f"bytes={start}-")
    return urllib.request.urlopen(request, timeout=60)


class Engine:
    def __init__(self, data_folder):
        self.data = Path(data_folder)
        self.lock = threading.RLock()
        self.server = None
        self.loaded = None
        self.last_used = time.time()
        self.stop_requested = threading.Event()
        # What the model is doing right now, for the page: its name, its thinking so far, and its speed.
        self.live = {"model": "", "thinking": "", "tokens": 0, "seconds": 0}
        self.thought = ""  # the thinking behind the last answer
        threading.Thread(target=self._free_when_idle, daemon=True).start()

    # ---------- starting and stopping ----------

    def _free_when_idle(self):
        while True:
            time.sleep(20)
            if self.lock.acquire(blocking=False):
                try:
                    if self.server and time.time() - self.last_used > IDLE_SECONDS:
                        self.unload()
                finally:
                    self.lock.release()

    def unload(self):
        with self.lock:
            if self.server:
                self.server.terminate()
                try:
                    self.server.wait(15)
                except subprocess.TimeoutExpired:
                    self.server.kill()
                    self.server.wait()
            self.server = None
            self.loaded = None

    def check_stop(self):
        if self.stop_requested.is_set():
            raise Stopped

    def _remote_file(self, name):
        """Returns (repository, file name, size) from the first place that has the model."""
        problems = []
        for repo, wanted in MODELS[name]:
            try:
                filename = wanted
                if wanted.endswith("$"):  # a pattern: ask Hugging Face for the exact name
                    with open_url(f"{HUB}/api/models/{repo}") as response:
                        files = [f["rfilename"] for f in json.load(response).get("siblings", [])]
                    filename = next((f for f in files if re.search(wanted, f, re.I) and "mmproj" not in f.lower()), None)
                    if not filename:
                        problems.append(f"{repo} has no matching file")
                        continue
                with open_url(f"{HUB}/{repo}/resolve/main/{filename}") as response:
                    return repo, filename, int(response.headers["Content-Length"])
            except (OSError, ValueError, KeyError, TypeError) as error:
                problems.append(f"{repo}: {error}")
        raise EngineError(f"Could not get {name} from Hugging Face. " + "; ".join(problems))

    def _model_file(self, name, say):
        """A plain file with no links in its path: Windows blocks links in SSH sessions."""
        remembered = self.data / "models.json"
        known = json.loads(remembered.read_text("utf-8")) if remembered.is_file() else {}
        for key in (name, MODELS[name][0][1]):  # by its name or by its repository
            if known.get(key) and Path(known[key]).is_file():
                return Path(known[key])

        cache = cache_folder()
        folder = cache.parent / "gguf"
        fixed = [f for _, f in MODELS[name] if not f.endswith("$")]
        found = next((folder / f for f in fixed if (folder / f).is_file()), None)
        if not found:
            repo, filename, total = self._remote_file(name)
            target = folder / Path(filename).name
            blobs = cache / ("models--" + repo.replace("/", "--")) / "blobs"
            if target.is_file() and target.stat().st_size == total:
                found = target
            elif blobs.is_dir():
                found = next((f for f in blobs.iterdir()
                              if f.is_file() and f.stat().st_size == total), None)
            if not found:
                self._download(f"{HUB}/{repo}/resolve/main/{filename}", target, total, name, say)
                found = target
        known[name] = str(found)
        remembered.write_text(json.dumps(known, indent=2), "utf-8")
        return found

    def _download(self, url, target, total, name, say):
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        done = part.stat().st_size if part.is_file() else 0
        if done > total:
            part.unlink()
            done = 0
        failures = 0
        while done < total:
            try:
                with open_url(url, done) as response:
                    if done and response.status != 206:
                        done = 0
                    with open(part, "ab" if done else "wb") as file:
                        while chunk := response.read(1 << 20):
                            self.check_stop()
                            file.write(chunk)
                            done += len(chunk)
                            failures = 0
                            say(f"Downloading {name}: {done / 1e9:.1f} of {total / 1e9:.1f} GB")
            except OSError as error:
                failures += 1
                if failures > 5:
                    raise EngineError(f"The {name} download keeps failing: {error}")
                time.sleep(3)
        part.replace(target)

    def _ready(self):
        try:
            with urllib.request.urlopen(URL + "/health", timeout=5) as response:
                return response.status == 200
        except OSError:
            return False

    def load(self, name, say):
        """Make this the model on the graphics card. Only one fits at a time."""
        self.last_used = time.time()
        if self.loaded == name and self.server and self.server.poll() is None:
            return
        self.unload()
        model_file = self._model_file(name, say)
        if shutil.which("llama-server"):
            command = ["llama-server"]
        elif shutil.which("llama"):
            command = ["llama", "serve"]
        else:
            raise EngineError("llama.cpp was not found. Run: winget install llama.cpp")
        if self._ready():
            raise EngineError(f"Another program is using port {PORT}. Close it and try again.")
        say(f"Loading {name}")
        self.live = {"model": name, "thinking": "", "tokens": 0, "seconds": 0, "loading": True}
        began = time.time()
        log_path = self.data / "llama.log"
        with open(log_path, "w", encoding="utf-8") as log:
            self.server = subprocess.Popen(
                [*command, "-m", str(model_file), "-c", str(CONTEXT[name]),
                 "--parallel", "1", "--host", "127.0.0.1", "--port", str(PORT)],
                stdout=log, stderr=subprocess.STDOUT,
            )
        while not self._ready():
            if self.server.poll() is not None:
                self.server = None
                tail = log_path.read_text("utf-8", errors="replace")[-600:]
                raise EngineError(f"{name} did not start. End of {log_path}:\n{tail}")
            if self.stop_requested.is_set():
                self.unload()
                raise Stopped
            time.sleep(0.5)
        self.loaded = name
        self.live = {"model": name, "thinking": "", "tokens": 0, "seconds": 0}
        with open(self.data / "loading.log", "a", encoding="utf-8") as log:  # to judge what changing models costs
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {name} {time.time() - began:.1f} s\n")

    def _post(self, path, body):
        self.check_stop()
        request = urllib.request.Request(
            URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=900) as response:
                answer = json.load(response)["choices"][0]
        except urllib.error.HTTPError as error:
            raise EngineError(f"llama.cpp refused the request: {error.read().decode(errors='replace')[:500]}")
        except OSError as error:
            raise EngineError(f"llama.cpp stopped answering: {error}")
        self.last_used = time.time()
        return answer

    def _stream(self, body, progress, may_give_up=True, tokens_allowed=THINKING_TOKENS, seconds_allowed=THINKING_SECONDS):
        """Like _post for a chat, but reports progress, can be stopped, and gives up when it
        takes too long (unless told not to). Returns the answer without the thinking, or None if it gave up."""
        self.check_stop()
        request = urllib.request.Request(
            URL + "/v1/chat/completions", json.dumps({**body, "stream": True}).encode(), {"Content-Type": "application/json"})
        answer, thinking, tokens, began, reported = "", "", 0, time.time(), 0
        self.thought, self.cut = "", False  # cut: the answer reached its limit
        progress(0, 0)
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                for raw in response:
                    self.check_stop()  # leaving this block closes the connection, which stops the model
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:") or line == "data: [DONE]":
                        continue
                    choice = (json.loads(line[5:]).get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    self.cut = self.cut or choice.get("finish_reason") == "length"
                    answer += delta.get("content") or ""
                    thinking += delta.get("reasoning_content") or ""
                    tokens += bool(delta.get("content") or delta.get("reasoning_content"))
                    spent = time.time() - began
                    self.thought = (thinking or (answer.split("</think>")[0] if "</think>" in answer else "")).strip()
                    self.live = {"model": self.loaded, "thinking": self.thought, "tokens": tokens, "seconds": spent}
                    if spent - reported >= 1:
                        reported = spent
                        progress(tokens, spent)
                    if may_give_up and (choice.get("finish_reason") == "length" or
                            not delta.get("content") and (tokens > tokens_allowed or spent > seconds_allowed)):
                        return None
        except urllib.error.HTTPError as error:
            raise EngineError(f"llama.cpp refused the request: {error.read().decode(errors='replace')[:500]}")
        except OSError as error:
            raise EngineError(f"llama.cpp stopped answering: {error}")
        self.last_used = time.time()
        return answer

    # ---------- translation ----------

    def translate_scene(self, lines, context="", glossary=(), history=(), say=lambda text: None):
        """Translate Japanese lines. Always returns one English line for each."""
        with self.lock:
            self.load("PLaMo", say)
            self.live = {"model": "PLaMo", "thinking": "", "tokens": 0, "seconds": 0}
            return self._translate(list(lines), context, glossary, list(history))

    def _translate(self, lines, context, glossary, history):
        source = "\n".join(lines)
        prompt = "<|plamo:tag|>dataset<|plamo:msg|>translation"
        if context:
            prompt += f"<|plamo:tag|>context<|plamo:msg|>{context}"
        if history:
            ja, en = zip(*history)
            prompt += ("<|plamo:tag|>input<|plamo:key|>lang<|plamo:val|>ja<|plamo:msg|>" + "\n".join(ja)
                       + "<|plamo:tag|>output<|plamo:key|>lang<|plamo:val|>en<|plamo:msg|>" + "\n".join(en))
        here = occurring([ja for ja, _ in glossary], source)
        terms = [(ja, en) for ja, en in glossary if ja in here]
        if terms:
            prompt += "<|plamo:tag|>glossary" + "".join(
                f"<|plamo:index|>{ja}<|plamo:item|>{en}" for ja, en in terms)
        prompt += (f"<|plamo:tag|>input<|plamo:key|>lang<|plamo:val|>ja<|plamo:msg|>{source}"
                   "<|plamo:tag|>output<|plamo:key|>lang<|plamo:val|>en<|plamo:msg|>")
        answer = self._post("/v1/completions", {
            "prompt": prompt, "temperature": 0, "max_tokens": min(3000, 200 + 3 * len(source)),
            "stop": ["<|plamo:tag|>", "<|plamo:bos|>"],
        })
        english = [line.strip() for line in answer["text"].splitlines() if line.strip()]
        if len(lines) == 1:
            return [" ".join(english)]
        if len(english) == len(lines) and answer.get("finish_reason") != "length":
            return english
        # The lines don't match up, so translate each half by itself.
        middle = len(lines) // 2
        first = self._translate(lines[:middle], context, glossary, history)
        second = self._translate(lines[middle:], context, glossary,
                                 latest([*history, *zip(lines[:middle], first)]))
        return first + second

    # ---------- asking Qwen or Gemma ----------

    def _ask(self, prompt, max_tokens, schema=None, temperature=0, seed=1, progress=lambda tokens, seconds: None):
        body = {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature, "seed": seed, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if schema:
            body["response_format"] = {
                "type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        return self._stream(body, progress, may_give_up=False).split("</think>")[-1].strip()

    def think(self, prompt, room, tokens, seconds, **sampling):
        """Let the loaded model think and then answer. What it thinks is never lost: at the limit, llama.cpp ends the thinking
        and the model answers from it. room: tokens for the answer. Returns the answer, the thinking, and whether it was cut.
        The answer is None if llama.cpp didn't end the thinking or it took too long. Then ask with after()."""
        answer = self._stream({
            "messages": [{"role": "user", "content": prompt}], "max_tokens": tokens + 100 + room, **sampling,
            "chat_template_kwargs": {"enable_thinking": True},
            # The first is the name in llama.cpp, the second the one that versions before b9982 read.
            "reasoning_budget_tokens": tokens, "thinking_budget_tokens": tokens, "reasoning_budget_message": OUT_OF_TIME,
        }, lambda *_: None, tokens_allowed=tokens + 100, seconds_allowed=seconds)
        thought = self.thought
        for marker in ("</think>", "<channel|>"):  # in case the thinking comes along
            answer = answer and answer.split(marker)[-1]
        ended = OUT_OF_TIME.strip()
        return (answer or "").strip() or None, thought.replace(ended, "").strip(), answer is None or ended in thought

    @staticmethod
    def after(prompt, thought):
        """The same request for a direct answer, with what the model had already worked out."""
        return f"{prompt}\n\nYou have already thought about this. Your notes, which may break off:\n{thought}\n\nAnswer now, from these notes." if thought else prompt

    # ---------- Gemma: fixing one line when asked ----------

    def suggest_fix(self, before, line, after, english, context, glossary, note, say, earlier=""):
        """Up to three new versions of one line, and why. before and after = [(japanese, english)]. earlier: passages of the book."""
        with self.lock:
            self.load("Gemma", say)
            pairs = lambda rows: "\n".join(f"{ja}\n→ {en or '(not translated)'}" for ja, en in rows)
            terms = [f"{ja} = {en}" for ja, en in glossary if ja in occurring([ja for ja, _ in glossary], line)]
            prompt = (
                "You are a literary translator revising one line of a Japanese novel with its editor.\n\n"
                + (f"About the story:\n{context}\n\n" if context else "")
                + (f"Earlier passages that may help:\n{earlier}\n\n" if earlier else "")
                + ("Names, spelled this way:\n" + "\n".join(terms) + "\n\n" if terms else "")
                + (f"Lines before:\n{pairs(before)}\n\n" if before else "")
                + f"The line:\n{line}\nCurrent English: {english}\n\n"
                + (f"Lines after:\n{pairs(after)}\n\n" if after else "")
                + (f"The editor's comment on this line:\n{note}\n\n"
                   "The comment tells you what the line should mean or how it should feel. It is not wording to copy. "
                   "Understand what the editor is after, then write the line the way a good novelist would in English, so "
                   "that it reads naturally between the lines around it. Rephrase freely, and keep what already works. If "
                   "the editor puts an exact phrase in quotation marks, use that phrase.\n\n" if note else
                   "The editor feels this line isn't right yet. Look for what is off in its meaning or how it reads, and "
                   "write it the way a good novelist would in English.\n\n"))
            tidy = lambda text: " ".join(text.replace("→", " ").split())
            found, why = [], ""

            def keep(versions):
                for text in versions:
                    text = tidy(text)
                    if text and text != tidy(english) and text not in found and not JAPANESE.search(text):
                        found.append(text)

            # First let the model think it through, then read its numbered list.
            say("Gemma is thinking")
            text, thought, _ = self.think(
                prompt + "Think briefly about what the line should say here and who does what in it. Then answer with "
                "three versions of the whole English line that differ in wording or tone, as a list numbered "
                "1. 2. 3. After them, on a line that begins with Why:, say in one short sentence what was wrong or what you changed.",
                600, THINKING_TOKENS, THINKING_SECONDS, temperature=1.0, top_p=0.95, top_k=64, seed=1)
            if text:
                keep(re.findall(r"^\s*\**[123][.)]\**\s*(.+)$", text, re.M))
                why = tidy((re.findall(r"^\s*\**Why:?\**:?\s*(.+)$", text, re.M) or [""])[-1])
            if found:
                return found[:3], why

            # No answer, or one that changes nothing: ask for a direct one, with what it has thought.
            say("Gemma is writing a direct answer")
            schema = {"type": "object", "additionalProperties": False, "required": ["change", "versions"], "properties": {
                "change": {"type": "string"},
                "versions": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "string"}}}}
            try:
                answer = json.loads(self._ask(
                    self.after(prompt + "First give change: in one sentence, what should be different in the line. Then give three "
                               "versions of the whole English line that differ in wording or tone.", thought),
                    1500, schema, temperature=0.8, seed=5))
                keep(answer["versions"])
                why = tidy(answer["change"])
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
            return found[:3], why


# ---------- splitting ----------

def cut_scene(lines, most_characters=SCENE_CHARACTERS, most_lines=SCENE_LINES):
    """Cut a long scene for a model, between exchanges rather than inside one."""
    size = sum(len(text) for _, text in lines)
    if len(lines) < 2 or (size <= most_characters and len(lines) <= most_lines):
        return [lines]
    count = max(-(-size // most_characters), -(-len(lines) // most_lines), 2)
    spoken = [text.startswith(("「", "『")) for _, text in lines]
    best, best_score, so_far = 1, None, 0
    for i in range(1, len(lines)):
        so_far += len(lines[i - 1][1])
        if i > 1 and (so_far > most_characters or i > most_lines):
            break
        score = abs(so_far / size - 1 / count) + abs(i / len(lines) - 1 / count)
        if spoken[i - 1] and spoken[i]:
            score += 0.35
        if best_score is None or score < best_score:
            best, best_score = i, score
    return [lines[:best], *cut_scene(lines[best:], most_characters, most_lines)]
