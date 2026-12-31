import { cn } from "cn"
import type { ComponentProps } from "react"

const look = "w-full min-w-0 rounded-lg border border-input bg-background placeholder:text-muted-foreground focus-visible:border-ring focus-visible:outline-1 focus-visible:outline-offset-0"

export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(look, "h-11 px-3", className)} {...props} />
}

export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea className={cn(look, "resize-y px-4 py-3", className)} {...props} />
}

export function Select({ className, ...props }: ComponentProps<"select">) {
  return <select className={cn(look, "h-11 px-3", className)} {...props} />
}
