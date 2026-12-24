import { Button as ButtonPrimitive } from "@base-ui/react/button";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  [
    "group/button font-control inline-flex shrink-0 cursor-pointer items-center justify-center gap-2 rounded-[6px] border text-[14px] leading-[20px] font-bold whitespace-nowrap select-none",
    "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-border-selected",
    "disabled:pointer-events-none disabled:cursor-not-allowed disabled:border-border disabled:bg-surface-3 disabled:text-muted-foreground disabled:shadow-none disabled:opacity-100",
    "aria-invalid:border-status-error",
    "[&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  ].join(" "),
  {
    variants: {
      variant: {
        default:
          "kz-keycap border-[#4e1cc2] bg-primary text-primary-foreground hover:bg-primary-hover active:bg-primary-active",
        primary:
          "kz-keycap border-[#4e1cc2] bg-primary text-primary-foreground hover:bg-primary-hover active:bg-primary-active",
        accent:
          "kz-keycap border-[#93bd00] bg-accent text-accent-foreground hover:bg-accent-hover active:bg-accent-active",
        graphite:
          "kz-keycap border-[#1d2028] bg-graphite text-graphite-foreground hover:bg-graphite-hover active:bg-graphite-active",
        secondary:
          "kz-keycap border-border-strong bg-surface-1 text-foreground hover:bg-surface-2 active:bg-surface-3",
        outline:
          "border-border-strong bg-transparent text-foreground transition-colors hover:bg-surface-2 active:bg-surface-3",
        ghost:
          "border-transparent bg-transparent text-foreground transition-colors hover:bg-surface-2 active:bg-surface-3",
        destructive:
          "kz-keycap border-status-error bg-surface-1 text-status-error hover:bg-surface-2 active:bg-surface-3",
        link: "border-transparent bg-transparent px-0 text-primary-emphasis underline-offset-4 hover:underline",
      },
      size: {
        sm: "h-8 max-sm:min-h-11 px-3 text-[13px]",
        default: "h-10 max-sm:min-h-11 px-4 text-[14px]",
        md: "h-10 max-sm:min-h-11 px-4 text-[14px]",
        lg: "h-12 px-5 text-[14px]",
        icon: "size-10 max-sm:size-11 px-0",
        "icon-sm": "size-8 max-sm:size-11 px-0",
        "icon-lg": "size-12 px-0",
      },
    },
    defaultVariants: {
      variant: "primary",
      size: "default",
    },
  }
);

function Button({
  className,
  variant = "primary",
  size = "default",
  ...props
}: ButtonPrimitive.Props & VariantProps<typeof buttonVariants>) {
  return (
    <ButtonPrimitive
      data-slot="button"
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  );
}

export { Button, buttonVariants };
