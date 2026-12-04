"use client";

import { AccessGuardState } from "@/components/guards/AccessGuardState";

export default function GlobalErrorPage({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <AccessGuardState variant="error" onRetry={reset} />;
}
