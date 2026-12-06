import { PublicShell } from "@/components/layout/PublicShell";
import { HomeShowcase } from "@/components/public/HomeShowcase";
import { getAppUrl } from "@/lib/env";

export default function HomePage() {
  const appUrl = getAppUrl();

  return (
    <PublicShell>
      <HomeShowcase appUrl={appUrl} />
    </PublicShell>
  );
}
