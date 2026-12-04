import { Suspense } from "react";
import { AuthFormCard } from "@/components/auth/AuthFormCard";

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="min-h-[340px]" />}>
      <AuthFormCard mode="login" />
    </Suspense>
  );
}
