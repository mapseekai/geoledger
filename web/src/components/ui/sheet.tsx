import { Dialog as DialogPrimitive } from "@base-ui/react/dialog";
import { IconX } from "@tabler/icons-react";
import { cva, type VariantProps } from "class-variance-authority";
import type * as React from "react";

import { cn } from "@/lib/utils";

function Sheet<Payload>(props: DialogPrimitive.Root.Props<Payload>) {
  return <DialogPrimitive.Root data-slot="sheet" {...props} />;
}

function SheetTrigger<Payload>(
  props: DialogPrimitive.Trigger.Props<Payload> &
    React.RefAttributes<HTMLElement>,
) {
  return <DialogPrimitive.Trigger data-slot="sheet-trigger" {...props} />;
}

function SheetClose(props: React.ComponentProps<typeof DialogPrimitive.Close>) {
  return <DialogPrimitive.Close data-slot="sheet-close" {...props} />;
}

function SheetPortal(
  props: React.ComponentProps<typeof DialogPrimitive.Portal>,
) {
  return <DialogPrimitive.Portal data-slot="sheet-portal" {...props} />;
}

function SheetBackdrop({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Backdrop>) {
  return (
    <DialogPrimitive.Backdrop
      data-slot="sheet-backdrop"
      className={cn(
        "fixed inset-0 z-50 bg-black/10 transition-opacity duration-150 motion-reduce:transition-none supports-backdrop-filter:backdrop-blur-xs data-[ending-style]:opacity-0 data-[starting-style]:opacity-0",
        className,
      )}
      {...props}
    />
  );
}

const sheetVariants = cva(
  "fixed z-50 flex flex-col border-border bg-background outline-none transition-[opacity,transform] duration-150 motion-reduce:transition-none focus-visible:ring-(length:--focus-ring-width) focus-visible:ring-ring/20 data-[ending-style]:opacity-0 data-[starting-style]:opacity-0",
  {
    variants: {
      side: {
        top: "inset-x-0 top-0 border-b data-[ending-style]:-translate-y-2 data-[starting-style]:-translate-y-2",
        bottom:
          "inset-x-0 bottom-0 border-t data-[ending-style]:translate-y-2 data-[starting-style]:translate-y-2",
        left: "inset-y-0 left-0 h-full border-r data-[ending-style]:-translate-x-2 data-[starting-style]:-translate-x-2",
        right:
          "inset-y-0 right-0 h-full border-l data-[ending-style]:translate-x-2 data-[starting-style]:translate-x-2",
      },
    },
    defaultVariants: {
      side: "right",
    },
  },
);

type SheetContentProps = Omit<
  React.ComponentProps<typeof DialogPrimitive.Popup>,
  "title"
> &
  VariantProps<typeof sheetVariants> & {
    container?: React.ComponentProps<
      typeof DialogPrimitive.Portal
    >["container"];
    hideClose?: boolean;
    showCloseButton?: boolean;
    closeLabel?: string;
  };

function SheetContent({
  container,
  side = "right",
  className,
  children,
  hideClose,
  showCloseButton = true,
  closeLabel = "Close",
  ...props
}: SheetContentProps) {
  const classes = (extra?: string) =>
    cn(
      sheetVariants({ side }),
      "shadow-(--elevation-modal,0_0_transparent)",
      extra,
    );
  return (
    <SheetPortal container={container}>
      <SheetBackdrop />
      <DialogPrimitive.Popup
        data-slot="sheet-content"
        data-side={side}
        className={
          typeof className === "function"
            ? (state) => classes(className(state))
            : classes(className)
        }
        {...props}
      >
        {children}
        {showCloseButton && !hideClose && (
          <SheetClose
            className="absolute top-3 inset-e-3 grid size-8 cursor-pointer place-items-center rounded-md text-muted-foreground hover:bg-accent/50 hover:text-foreground focus-visible:outline-none focus-visible:ring-(length:--focus-ring-width) focus-visible:ring-ring/20"
            aria-label={closeLabel}
          >
            <IconX aria-hidden="true" size={14} />
          </SheetClose>
        )}
      </DialogPrimitive.Popup>
    </SheetPortal>
  );
}

function SheetHeader({
  reserveClose = false,
  className,
  ...props
}: React.ComponentProps<"div"> & { reserveClose?: boolean }) {
  return (
    <div
      data-slot="sheet-header"
      className={cn(
        "flex flex-col gap-1 border-b border-border px-4 py-3",
        reserveClose && "pe-12",
        className,
      )}
      {...props}
    />
  );
}

function SheetTitle({
  truncate = false,
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Title> & {
  truncate?: boolean;
}) {
  return (
    <DialogPrimitive.Title
      data-slot="sheet-title"
      className={cn("text-headline-md", truncate && "truncate", className)}
      {...props}
    />
  );
}

function SheetDescription({
  truncate = false,
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Description> & {
  truncate?: boolean;
}) {
  return (
    <DialogPrimitive.Description
      data-slot="sheet-description"
      className={cn(
        "text-body-md text-muted-foreground",
        truncate && "truncate",
        className,
      )}
      {...props}
    />
  );
}

function SheetBody({
  variant = "default",
  className,
  ...props
}: React.ComponentProps<"div"> & { variant?: "default" | "padded" }) {
  return (
    <div
      data-slot="sheet-body"
      className={cn(
        "min-h-0 flex-1 overflow-auto overscroll-contain",
        variant === "padded" && "flex flex-col gap-3 p-4 text-body-md",
        className,
      )}
      {...props}
    />
  );
}

function SheetFooter({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="sheet-footer"
      className={cn(
        "flex items-center justify-end gap-2 border-t border-border bg-background px-4 py-3",
        className,
      )}
      {...props}
    />
  );
}

export {
  Sheet,
  SheetBackdrop,
  SheetBody,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetPortal,
  SheetTitle,
  SheetTrigger,
};
