import { Suspense } from "react";
import { AuthCallbackView } from "@/components/auth/AuthCallbackView";

export default function AuthCallbackPage() {
  return (
    <Suspense fallback={<div className="min-h-[220px]" />}>
      <AuthCallbackView />
    </Suspense>
  );
}
