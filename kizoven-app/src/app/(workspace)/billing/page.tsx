import { Suspense } from "react";
import { BillingWorkspace } from "@/components/billing/BillingWorkspace";

export default function BillingPage() {
  return (
    <Suspense fallback={<div className="min-h-[50vh]" />}>
      <BillingWorkspace />
    </Suspense>
  );
}
