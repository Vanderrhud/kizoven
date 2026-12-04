import { Suspense } from "react";
import { AuthFormCard } from "@/components/auth/AuthFormCard";

export default function SignupPage() {
  return (
    <Suspense fallback={<div className="min-h-[380px]" />}>
      <AuthFormCard mode="signup" />
    </Suspense>
  );
}
