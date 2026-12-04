import { cn } from "@/lib/utils";

interface KizovenLogoProps {
  className?: string;
  size?: "sm" | "md" | "lg";
}

const SIZE_CLASSES: Record<NonNullable<KizovenLogoProps["size"]>, string> = {
  sm: "text-lg",
  md: "text-xl",
  lg: "text-2xl",
};

export function KizovenLogo({ className, size = "md" }: KizovenLogoProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 font-heading font-bold tracking-tight text-foreground select-none",
        SIZE_CLASSES[size],
        className
      )}
    >
      <span
        aria-hidden="true"
        className="size-2.5 shrink-0 rounded-full bg-primary shadow-[0_0_0_3px_color-mix(in_srgb,var(--primary)_20%,transparent)]"
      />
      <span>kizoven</span>
    </span>
  );
}
