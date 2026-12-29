import { Button as ButtonPrimitive } from "@base-ui/react/button";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "group/button inline-flex shrink-0 items-center justify-center rounded-md border border-transparent bg-clip-padding text-body-md-medium whitespace-nowrap transition-[background-color,border-color,color,transform] outline-none select-none focus-visible:border-ring focus-visible:ring-(length:--focus-ring-width) focus-visible:ring-ring/20 active:not-aria-[haspopup]:translate-y-px disabled:pointer-events-none disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-1 aria-invalid:ring-destructive/20 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground hover:bg-primary/80",
        outline:
          "border-border bg-card hover:border-border-strong hover:bg-accent/50 hover:text-foreground aria-expanded:border-border-strong aria-expanded:bg-accent/50 aria-expanded:text-foreground dark:border-input dark:bg-input/30 dark:hover:border-border-strong dark:hover:bg-accent/50 dark:aria-expanded:border-border-strong dark:aria-expanded:bg-accent/50 dark:aria-expanded:text-foreground",
        secondary:
          "bg-secondary text-secondary-foreground hover:bg-accent/50 aria-expanded:bg-accent/50 aria-expanded:text-secondary-foreground",
        ghost:
          "hover:bg-accent/50 hover:text-foreground aria-expanded:bg-accent/50 aria-expanded:text-foreground",
        destructive:
          "border-destructive/10 bg-destructive/10 text-destructive hover:border-destructive/20 hover:bg-destructive/20 focus-visible:border-destructive/40 focus-visible:ring-destructive/20 dark:border-destructive/20 dark:bg-destructive/20 dark:hover:border-destructive/30 dark:hover:bg-destructive/30 dark:focus-visible:ring-destructive/40",
        link: "text-primary underline-offset-4 hover:underline",
        plain:
          "bg-transparent text-foreground hover:bg-transparent aria-expanded:bg-transparent",
        field:
          "border-input bg-input-surface text-foreground font-normal hover:border-border-strong hover:bg-accent/50 aria-expanded:border-border-strong aria-expanded:bg-accent/50",
        card: "border-border bg-background text-foreground transition-[background-color,border-color,color] motion-reduce:transition-none hover:border-primary hover:bg-primary/5",
        dashed:
          "border-dashed border-border-strong bg-transparent text-muted-foreground hover:border-primary hover:text-primary hover:bg-accent/50",
        "segment-grid":
          "rounded-none border-s-0 border-t-0 border-border bg-background text-foreground hover:bg-accent/50",
        swatch:
          "border-border bg-background text-muted-foreground hover:bg-accent/50 data-[selected=true]:outline-2 data-[selected=true]:outline-offset-1 data-[selected=true]:outline-primary",
        row: "gap-0 rounded-none border-x-0 border-t-0 border-b border-border/60 bg-transparent text-inherit hover:bg-accent/50 data-[selected=true]:ring-1 data-[selected=true]:ring-primary/40 data-[selected=true]:ring-inset data-[selected=true]:[&>div>span]:text-primary",
        map: "border-border bg-card text-muted-foreground hover:bg-accent/50 hover:text-foreground",
        category:
          "border-0 bg-transparent px-2.5 pe-16 text-start hover:bg-accent/50 data-[selected=true]:font-medium",
        resize:
          "border-0 bg-border/40 hover:bg-primary/40 focus-visible:ring-1 disabled:cursor-default data-[hidden=true]:opacity-0",
        dismiss:
          "rounded-full border-border bg-background text-muted-foreground hover:bg-(--background) hover:border-destructive hover:text-destructive",
        date: "border-border bg-card hover:border-border-strong hover:bg-accent/50 aria-expanded:border-border-strong aria-expanded:bg-accent/50",
        menu: "border-y-0 border-e-0 border-s-2 border-s-transparent text-foreground hover:bg-accent/50 data-[selected=true]:border-s-primary",
        nav: "relative justify-start gap-2 border-0 bg-transparent px-2.5 text-start text-body-md-strong text-foreground hover:bg-accent/50 before:absolute before:inset-y-0 before:start-0 before:w-0.5 before:bg-primary before:opacity-0",
        "nav-leaf":
          "relative justify-start gap-2 border-0 bg-transparent ps-7 pe-2.5 text-start text-body-md text-foreground hover:bg-accent/50 before:absolute before:inset-y-0 before:start-0 before:w-0.5 before:bg-primary before:opacity-0",
      },
      size: {
        default:
          "h-8 gap-1.5 px-2.5 has-data-[icon=inline-end]:pe-2 has-data-[icon=inline-start]:ps-2",
        xs: "h-6 gap-1 px-2 text-body-md has-data-[icon=inline-end]:pe-1.5 has-data-[icon=inline-start]:ps-1.5 [&_svg:not([class*='size-'])]:size-3",
        sm: "h-7 gap-1 px-2.5 has-data-[icon=inline-end]:pe-1.5 has-data-[icon=inline-start]:ps-1.5 [&_svg:not([class*='size-'])]:size-3.5",
        lg: "h-9 gap-1.5 px-2.5 has-data-[icon=inline-end]:pe-2 has-data-[icon=inline-start]:ps-2",
        icon: "size-8",
        "icon-2xs": "size-4 p-0 [&_svg:not([class*='size-'])]:size-2.5",
        "icon-xs": "size-6 [&_svg:not([class*='size-'])]:size-3",
        "icon-sm": "size-7",
        "icon-lg": "size-9",
        content: "h-auto gap-2 p-0",
        tile: "h-auto gap-1 p-1",
        card: "h-auto gap-2 p-3",
        menu: "h-auto gap-2.5 px-2 py-2",
        swatch: "size-6 p-0 text-label-md",
        resize: "h-1.5 gap-0 p-0",
      },
    },
    compoundVariants: [{ variant: "map", size: "content", className: "gap-0" }],
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

function Button({
  reveal = false,
  tone = "default",
  selected = false,
  motion = "default",
  className,
  variant = "default",
  size = "default",
  ...props
}: ButtonPrimitive.Props &
  VariantProps<typeof buttonVariants> & {
    reveal?: boolean;
    tone?: "default" | "muted" | "primary" | "destructive";
    selected?: boolean;
    motion?: "default" | "none";
  }) {
  const classes = (extra?: string) =>
    cn(
      buttonVariants({ variant, size }),
      reveal &&
        "opacity-0 transition-opacity group-hover:opacity-100 group-hover/stop:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 motion-reduce:transition-none [@media(hover:none)]:opacity-100",
      tone === "muted" && "text-muted-foreground hover:text-foreground",
      variant === "date" &&
        (tone === "muted"
          ? "aria-expanded:text-muted-foreground aria-expanded:hover:text-muted-foreground"
          : "aria-expanded:text-foreground aria-expanded:hover:text-foreground"),
      variant === "category" && "pe-16",
      variant === "row" && "gap-0",
      tone === "primary" && "text-primary hover:text-primary",
      tone === "destructive" &&
        "text-destructive hover:text-destructive hover:bg-destructive/10",
      selected &&
        (variant === "card"
          ? "border-primary bg-primary/5 hover:border-primary hover:bg-primary/5"
          : "bg-selection-bg text-primary hover:bg-selection-bg hover:text-primary"),
      selected &&
        (variant === "nav" || variant === "nav-leaf") &&
        "before:opacity-100",
      motion === "none" &&
        "transition-none active:not-aria-[haspopup]:translate-y-0",
      extra,
    );
  return (
    <ButtonPrimitive
      data-slot="button"
      data-size={size}
      data-variant={variant}
      data-selected={selected || undefined}
      className={
        typeof className === "function"
          ? (state) => classes(className(state))
          : classes(className)
      }
      {...props}
    />
  );
}

export { Button, buttonVariants };
