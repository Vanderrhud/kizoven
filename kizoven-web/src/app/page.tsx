import { Space_Grotesk } from "next/font/google";
import { PublicShell } from "@/components/layout/PublicShell";
import { HomeShowcase } from "@/components/public/HomeShowcase";
import { getAppUrl } from "@/lib/env";

const space = Space_Grotesk({ subsets: ["latin"] });

export default function HomePage() {
  return (
    <PublicShell>
      <div className={space.className}>
        <HomeShowcase appUrl={getAppUrl()} />
      </div>
    </PublicShell>
  );
}
