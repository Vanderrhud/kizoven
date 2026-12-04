import Link from "next/link";
import { KizovenLogo } from "@/components/brand/KizovenLogo";
import { DotPattern } from "@/components/ui/dot-pattern";
import { getWebUrl } from "@/lib/env";

export default function AuthLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const webUrl = getWebUrl();

  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center overflow-hidden bg-background px-4 py-10">
      <DotPattern
        width={26}
        height={26}
        cr={1}
        className="pointer-events-none [mask-image:radial-gradient(520px_circle_at_center,white,transparent)] text-muted-foreground/20"
      />

      <div className="relative z-10 mb-7">
        <Link href={webUrl} aria-label="Kizoven">
          <KizovenLogo size="lg" />
        </Link>
      </div>

      <main className="studio-surface relative z-10 w-full max-w-[440px] p-6 sm:p-8">
        {children}
      </main>
    </div>
  );
}
