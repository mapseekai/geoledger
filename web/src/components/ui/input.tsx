import { Input as InputPrimitive } from "@base-ui/react/input";
import type * as React from "react";

import { cn } from "@/lib/utils";

function Input({
  controlSize = "default",
  numeric = false,
  leadingIcon = false,
  tone = "default",
  className,
  type,
  ...props
}: React.ComponentProps<"input"> & {
  controlSize?: "xs" | "sm" | "default";
  numeric?: boolean;
  leadingIcon?: boolean;
  tone?: "default" | "muted" | "code";
}) {
  return (
    <InputPrimitive
      type={type}
      data-slot="input"
      className={cn(
        "h-8 w-full min-w-0 rounded-md border border-input bg-input-surface px-2.5 py-1 text-body-md transition-colors outline-none file:inline-flex file:h-6 file:border-0 file:bg-transparent file:text-body-md-medium file:text-foreground placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-(length:--focus-ring-width) focus-visible:ring-ring/20 disabled:pointer-events-none disabled:cursor-not-allowed disabled:bg-input/50 disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-(length:--focus-ring-width) aria-invalid:ring-destructive/20 md:text-body-md dark:disabled:bg-input/80 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40",
        controlSize === "xs" && "h-6 px-2 text-body-sm md:text-body-sm",
        controlSize === "sm" && "h-7 text-body-sm md:text-body-sm",
        numeric && "tabular-nums",
        leadingIcon && "ps-8",
        tone === "muted" && "text-muted-foreground",
        tone === "code" && "uppercase tracking-[0.04em]",
        className,
      )}
      {...props}
    />
  );
}

export { Input };
