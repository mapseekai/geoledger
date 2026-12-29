"use client";

import { cva, type VariantProps } from "class-variance-authority";
import { useMemo } from "react";

import { cn } from "@/lib/utils";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";

function FieldSet({
  density = "default",
  className,
  ...props
}: React.ComponentProps<"fieldset"> & {
  density?: "default" | "compact" | "tight";
}) {
  return (
    <fieldset
      data-slot="field-set"
      className={cn(
        "flex flex-col gap-4 has-[>[data-slot=checkbox-group]]:gap-3 has-[>[data-slot=radio-group]]:gap-3",
        density === "compact" && "gap-2",
        density === "tight" && "gap-1.5",
        className,
      )}
      {...props}
    />
  );
}

function FieldRequiredIndicator() {
  return (
    <span
      aria-hidden="true"
      data-slot="field-required-indicator"
      className="text-destructive after:content-['*']"
    />
  );
}

function FieldLabelContent({
  children,
  required,
}: {
  children: React.ReactNode;
  required?: boolean;
}) {
  if (!required) return children;

  return (
    <span
      data-slot="field-label-content"
      className="inline-flex items-center gap-0.5"
    >
      {children}
      <FieldRequiredIndicator />
    </span>
  );
}

function FieldLegend({
  className,
  variant = "legend",
  children,
  required,
  ...props
}: React.ComponentProps<"legend"> & {
  variant?: "legend" | "label";
  required?: boolean;
}) {
  return (
    <legend
      data-slot="field-legend"
      data-variant={variant}
      className={cn(
        "mb-2.5 font-medium data-[variant=label]:text-body-md-medium data-[variant=legend]:text-headline-sm",
        className,
      )}
      {...props}
    >
      <FieldLabelContent required={required}>{children}</FieldLabelContent>
    </legend>
  );
}

function FieldGroup({
  density = "default",
  variant = "default",
  className,
  ...props
}: React.ComponentProps<"div"> & {
  density?: "default" | "compact" | "tight" | "flush";
  variant?: "default" | "panel" | "section" | "options";
}) {
  return (
    <div
      data-slot="field-group"
      className={cn(
        "group/field-group @container/field-group flex w-full flex-col gap-5 data-[slot=checkbox-group]:gap-3 *:data-[slot=field-group]:gap-4",
        density === "compact" && "gap-3",
        density === "tight" && "gap-1",
        density === "flush" && "gap-0",
        variant === "panel" && "rounded-md border border-border p-3",
        variant === "section" && "p-4",
        variant === "options" &&
          "gap-0 overflow-hidden rounded-md border border-border bg-background py-1",
        className,
      )}
      {...props}
    />
  );
}

const fieldVariants = cva(
  "group/field m-0 flex min-w-0 w-full gap-2 border-0 p-0 data-[invalid=true]:text-destructive",
  {
    variants: {
      orientation: {
        vertical: "flex-col *:w-full [&>.sr-only]:w-auto",
        horizontal:
          "flex-row items-center has-[>[data-slot=field-content]]:items-start *:data-[slot=field-label]:flex-auto has-[>[data-slot=field-content]]:[&>[role=checkbox],[role=radio]]:mt-px",
        responsive:
          "flex-col *:w-full @md/field-group:flex-row @md/field-group:items-center @md/field-group:*:w-auto @md/field-group:has-[>[data-slot=field-content]]:items-start @md/field-group:*:data-[slot=field-label]:flex-auto [&>.sr-only]:w-auto @md/field-group:has-[>[data-slot=field-content]]:[&>[role=checkbox],[role=radio]]:mt-px",
      },
    },
    defaultVariants: {
      orientation: "vertical",
    },
  },
);

function Field({
  density = "default",
  variant = "default",
  className,
  orientation = "vertical",
  ...props
}: React.ComponentProps<"fieldset"> &
  VariantProps<typeof fieldVariants> & {
    density?: "default" | "compact" | "comfortable";
    variant?: "default" | "option";
  }) {
  return (
    <fieldset
      data-slot="field"
      data-orientation={orientation}
      className={cn(
        fieldVariants({ orientation }),
        density === "compact" && "gap-1.5",
        density === "comfortable" && "gap-3",
        variant === "option" &&
          "h-7 items-center gap-2 rounded-sm px-2 py-1.5 hover:bg-accent/50",
        className,
      )}
      {...props}
    />
  );
}

function FieldContent({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="field-content"
      className={cn(
        "group/field-content flex flex-1 flex-col gap-0.5 leading-snug",
        className,
      )}
      {...props}
    />
  );
}

function FieldLabel({
  align = "default",
  className,
  children,
  required,
  ...props
}: React.ComponentProps<typeof Label> & { required?: boolean } & {
  align?: "default" | "control";
}) {
  return (
    <Label
      data-slot="field-label"
      className={cn(
        "group/field-label peer/field-label flex w-fit text-body-md-medium gap-2 leading-snug group-data-[disabled=true]/field:opacity-50 has-data-checked:border-primary/30 has-data-checked:bg-primary/5 has-[>[data-slot=field]]:rounded-md has-[>[data-slot=field]]:border *:data-[slot=field]:p-2 dark:has-data-checked:border-primary/20 dark:has-data-checked:bg-primary/10",
        "has-[>[data-slot=field]]:w-full has-[>[data-slot=field]]:flex-col",
        align === "control" && "pt-2",
        className,
      )}
      {...props}
    >
      <FieldLabelContent required={required}>{children}</FieldLabelContent>
    </Label>
  );
}

function FieldTitle({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="field-label"
      className={cn(
        "flex w-fit items-center gap-2 text-body-md/relaxed group-data-[disabled=true]/field:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

function FieldDescription({
  size = "default",
  className,
  ...props
}: React.ComponentProps<"p"> & { size?: "default" | "sm" }) {
  return (
    <p
      data-slot="field-description"
      className={cn(
        "text-start text-body-md/relaxed leading-normal font-normal text-muted-foreground group-has-data-[orientation=horizontal]/field:text-balance [[data-variant=legend]+&]:-mt-1.5",
        "last:mt-0 nth-last-2:-mt-1",
        "[&>a]:underline [&>a]:underline-offset-4 [&>a:hover]:text-primary",
        size === "sm" && "text-body-sm",
        className,
      )}
      {...props}
    />
  );
}

function FieldSeparator({
  children,
  className,
  ...props
}: React.ComponentProps<"div"> & {
  children?: React.ReactNode;
}) {
  return (
    <div
      data-slot="field-separator"
      data-content={!!children}
      className={cn(
        "relative -my-2 h-5 text-body-md group-data-[variant=outline]/field-group:-mb-2",
        className,
      )}
      {...props}
    >
      <Separator className="absolute inset-0 top-1/2" />
      {children && (
        <span
          className="relative mx-auto block w-fit bg-background px-2 text-muted-foreground"
          data-slot="field-separator-content"
        >
          {children}
        </span>
      )}
    </div>
  );
}

function FieldError({
  className,
  children,
  errors,
  ...props
}: React.ComponentProps<"div"> & {
  errors?: Array<{ message?: string } | undefined>;
}) {
  const content = useMemo(() => {
    if (children) {
      return children;
    }

    if (!errors?.length) {
      return null;
    }

    const uniqueErrors = [
      ...new Set(
        errors
          .map((error) => error?.message)
          .filter((message): message is string => !!message),
      ),
    ];

    if (uniqueErrors.length === 1) {
      return uniqueErrors[0];
    }

    return (
      <ul className="ms-4 flex list-disc flex-col gap-1">
        {uniqueErrors.map((message) => (
          <li key={message}>{message}</li>
        ))}
      </ul>
    );
  }, [children, errors]);

  if (!content) {
    return null;
  }

  return (
    <div
      role="alert"
      data-slot="field-error"
      className={cn("text-body-md text-destructive", className)}
      {...props}
    >
      {content}
    </div>
  );
}

export {
  Field,
  FieldContent,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSeparator,
  FieldSet,
  FieldTitle,
};
