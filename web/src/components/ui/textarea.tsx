import type * as React from "react";

import { cn } from "@/lib/utils";

function Textarea({
  density = "default",
  className,
  ...props
}: React.ComponentProps<"textarea"> & { density?: "default" | "compact" }) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        "flex field-sizing-content min-h-16 w-full rounded-md border border-input bg-input-surface px-2.5 py-2 text-body-md transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-(length:--focus-ring-width) focus-visible:ring-ring/20 disabled:cursor-not-allowed disabled:bg-input/50 disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-(length:--focus-ring-width) aria-invalid:ring-destructive/20 md:text-body-md dark:disabled:bg-input/80 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40",
        density === "compact" && "p-2 text-body-sm",
        className,
      )}
      {...props}
    />
  );
}

export { Textarea };
