"use client";

import type * as React from "react";

import { cn } from "@/lib/utils";

function Label({
  tone = "default",
  spacing = "default",
  className,
  children,
  htmlFor,
  ...props
}: React.ComponentProps<"label"> & {
  tone?: "default" | "muted" | "destructive";
  spacing?: "default" | "wide";
}) {
  return (
    <label
      data-slot="label"
      htmlFor={htmlFor}
      className={cn(
        "flex items-center gap-2 text-body-md leading-none select-none group-data-[disabled=true]:pointer-events-none group-data-[disabled=true]:opacity-50 peer-disabled:cursor-not-allowed peer-disabled:opacity-50",
        tone === "muted" && "text-muted-foreground",
        tone === "destructive" && "text-destructive",
        spacing === "wide" && "gap-3",
        className,
      )}
      {...props}
    >
      {children}
    </label>
  );
}

export { Label };
