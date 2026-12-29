"use client";

import { IconCheck, IconClipboard } from "@tabler/icons-react";
import { type ComponentProps, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { IconButton, type IconButtonSize } from "@/components/ui/icon-button";

type CopyButtonProps = Omit<
  ComponentProps<"button">,
  "children" | "onClick"
> & {
  content: string;
  variant?: "icon" | "text" | "ghost";
  label?: string;
  copiedLabel?: string;
  duration?: number;
  textSize?: ComponentProps<typeof Button>["size"];
  iconSize?: IconButtonSize;
  onCopy?: () => void;
  onCopiedChange?: (copied: boolean) => void;
  onCopyError?: (error: unknown) => void;
};

function CopyButton({
  content,
  variant = "icon",
  label = "Copy",
  copiedLabel = "Copied",
  duration = 2000,
  textSize = "sm",
  iconSize = "xs",
  onCopy,
  onCopiedChange,
  onCopyError,
  type = "button",
  "aria-label": ariaLabel,
  ...props
}: CopyButtonProps) {
  const [copied, setCopied] = useState(false);
  const resetTimer = useRef<number | undefined>(undefined);

  useEffect(
    () => () => {
      window.clearTimeout(resetTimer.current);
    },
    [],
  );

  const handleCopy = () => {
    window.clearTimeout(resetTimer.current);

    Promise.resolve()
      .then(() => navigator.clipboard.writeText(content))
      .then(() => {
        setCopied(true);
        onCopiedChange?.(true);
        onCopy?.();
        resetTimer.current = window.setTimeout(() => {
          setCopied(false);
          onCopiedChange?.(false);
          resetTimer.current = undefined;
        }, duration);
      })
      .catch((error: unknown) => {
        setCopied(false);
        onCopiedChange?.(false);
        onCopyError?.(error);
      });
  };

  const currentLabel = copied ? copiedLabel : label;
  const accessibleLabel = copied ? copiedLabel : (ariaLabel ?? label);
  const icon = copied ? (
    <IconCheck data-icon="inline-start" className="text-primary" />
  ) : (
    <IconClipboard data-icon="inline-start" />
  );

  if (variant === "icon") {
    return (
      <IconButton
        type={type}
        data-slot="copy-button"
        size={iconSize}
        label={accessibleLabel}
        tooltip={currentLabel}
        onClick={(event) => {
          event.stopPropagation();
          handleCopy();
        }}
        {...props}
      >
        {icon}
        <span className="sr-only" aria-live="polite">
          {copied ? copiedLabel : ""}
        </span>
      </IconButton>
    );
  }

  return (
    <Button
      type={type}
      data-slot="copy-button"
      variant={variant === "ghost" ? "ghost" : "outline"}
      size={textSize}
      aria-label={accessibleLabel}
      onClick={(event) => {
        event.stopPropagation();
        handleCopy();
      }}
      {...props}
    >
      {icon}
      <span aria-live="polite">{currentLabel}</span>
    </Button>
  );
}

export type { CopyButtonProps };
export { CopyButton };
