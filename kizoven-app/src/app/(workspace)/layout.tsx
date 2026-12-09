import { Suspense } from "react";
import { WorkspaceAuthGuard } from "@/components/auth/WorkspaceAuthGuard";
import { AppShell } from "@/components/layout/AppShell";

export default function WorkspaceLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <Suspense fallback={<div className="min-h-screen bg-background" />}>
      <WorkspaceAuthGuard>
        <AppShell>{children}</AppShell>
      </WorkspaceAuthGuard>
    </Suspense>
  );
}
