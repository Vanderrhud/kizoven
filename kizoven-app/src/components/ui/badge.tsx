import { mergeProps } from "@base-ui/react/merge-props";
import { useRender } from "@base-ui/react/use-render";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "group/badge font-control inline-flex h-6 w-fit shrink-0 items-center justify-center gap-1.5 rounded-[2px] border px-2 text-[11px] leading-[16px] font-bold tracking-[0.04em] whitespace-nowrap select-none [&>svg]:pointer-events-none [&>svg]:size-3!",
  {
    variants: {
      variant: {
        default: "border-border bg-surface-2 text-foreground",
        neutral: "border-border bg-surface-2 text-muted-foreground",
        secondary: "border-border bg-surface-3 text-foreground",
        primary: "border-primary bg-primary text-primary-foreground",
        accent: "border-[#93bd00] bg-accent text-accent-foreground",
        graphite: "border-[#1d2028] bg-graphite text-graphite-foreground",
        info: "border-status-info/40 bg-status-info/10 text-status-info",
        success:
          "border-status-success/40 bg-status-success/10 text-status-success",
        warning:
          "border-status-warning/40 bg-status-warning/10 text-status-warning",
        destructive:
          "border-status-error/40 bg-status-error/10 text-status-error",
        error: "border-status-error/40 bg-status-error/10 text-status-error",
        "display-success":
          "border-[#71d9a5]/50 bg-[#151923] text-[#71d9a5]",
        "display-info":
          "border-[#8db8ff]/50 bg-[#151923] text-[#8db8ff]",
        "display-error":
          "border-[#ff8b83]/50 bg-[#151923] text-[#ff8b83]",
        outline: "border-border-strong bg-transparent text-foreground",
      },
    },
    defaultVariants: {
      variant: "neutral",
    },
  }
);

function Badge({
  className,
  variant = "neutral",
  render,
  ...props
}: useRender.ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return useRender({
    defaultTagName: "span",
    props: mergeProps<"span">(
      {
        className: cn(badgeVariants({ variant }), className),
      },
      props
    ),
    render,
    state: {
      slot: "badge",
      variant,
    },
  });
}

export { Badge, badgeVariants };
