"use client";

import { Switch as SwitchPrimitive } from "@base-ui/react/switch";
import { cn } from "@/lib/utils";

function Switch({ className, ...props }: SwitchPrimitive.Root.Props) {
  return (
    <SwitchPrimitive.Root
      data-slot="switch"
      className={cn(
        "peer group/switch relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border border-border-strong bg-surface-3 p-0.5 transition-colors outline-none after:absolute after:-inset-x-2 after:-inset-y-3",
        "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-border-selected",
        "data-checked:border-primary data-checked:bg-primary",
        "data-disabled:pointer-events-none data-disabled:cursor-not-allowed data-disabled:border-border data-disabled:bg-surface-3 data-disabled:opacity-100",
        className
      )}
      {...props}
    >
      <SwitchPrimitive.Thumb
        data-slot="switch-thumb"
        className="pointer-events-none block size-4 rounded-full bg-surface-1 shadow-[0_1px_2px_rgba(0,0,0,0.28)] transition-transform duration-[120ms] ease-[var(--ease-standard)] data-checked:translate-x-4 data-checked:bg-primary-foreground data-unchecked:translate-x-0"
      />
    </SwitchPrimitive.Root>
  );
}

export { Switch };
