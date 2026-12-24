import type { Metadata } from "next";
import localFont from "next/font/local";
import "@fontsource-variable/saira/wdth.css";
import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-sans/700.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "@fontsource/ibm-plex-mono/600.css";
import { NextIntlClientProvider } from "next-intl";
import { getLocale, getMessages, getTranslations } from "next-intl/server";
import { ThemeProvider } from "@/components/theme-provider";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { getWebUrl } from "@/lib/env";
import { cn } from "@/lib/utils";
import "./globals.css";

const openGorton = localFont({
  src: [
    {
      path: "../assets/fonts/open-gorton/OpenGorton-Regular.otf",
      weight: "400",
      style: "normal",
    },
    {
      path: "../assets/fonts/open-gorton/OpenGorton-Bold.otf",
      weight: "700",
      style: "normal",
    },
  ],
  variable: "--font-open-gorton",
  display: "swap",
  fallback: ["IBM Plex Sans", "ui-sans-serif", "system-ui", "sans-serif"],
});

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("meta");
  return {
    metadataBase: new URL(getWebUrl()),
    title: {
      default: t("title"),
      template: `%s | ${t("title")}`,
    },
    description: t("description"),
    robots: {
      index: true,
      follow: true,
    },
  };
}

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const locale = await getLocale();
  const messages = await getMessages();

  return (
    <html
      lang={locale}
      suppressHydrationWarning
      className={cn("h-full antialiased", openGorton.variable)}
    >
      <body className="min-h-full overflow-x-clip bg-background text-foreground selection:bg-primary/20 selection:text-foreground">
        <NextIntlClientProvider locale={locale} messages={messages}>
          <ThemeProvider
            attribute="class"
            defaultTheme="light"
            enableSystem={false}
            disableTransitionOnChange
          >
            <TooltipProvider>
              {children}
              <Toaster position="top-right" />
            </TooltipProvider>
          </ThemeProvider>
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
