import { Suspense } from "react";
import { ImageUpscalerWorkbench } from "@/components/upscaler/ImageUpscalerWorkbench";

export default function UpscalerPage() {
  return (
    <Suspense fallback={<div className="min-h-[60vh]" />}>
      <ImageUpscalerWorkbench />
    </Suspense>
  );
}
