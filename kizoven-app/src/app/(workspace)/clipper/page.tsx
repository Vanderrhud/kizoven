import * as React from "react";
import { Loader2 } from "lucide-react";
import { ClipperWorkbench } from "@/components/clipper/ClipperWorkbench";

export default function ClipperPage() {
  return (
    <React.Suspense
      fallback={
        <div className="flex items-center justify-center py-24">
          <Loader2 className="size-6 animate-spin text-primary" />
        </div>
      }
    >
      <ClipperWorkbench />
    </React.Suspense>
  );
}
