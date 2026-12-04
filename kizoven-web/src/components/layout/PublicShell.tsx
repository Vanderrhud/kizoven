"use client";

import * as React from "react";
import Link from "next/link";
import { ChevronDown, Menu, Scissors, Sparkles, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { KizovenLogo } from "@/components/brand/KizovenLogo";
import { ThemeToggle } from "@/components/layout/ThemeToggle";
import { Button, buttonVariants } from "@/components/ui/button";
import { ScrollProgress } from "@/components/ui/scroll-progress";
import {
  Drawer,
  DrawerClose,
  DrawerContent,
  DrawerHeader,
  DrawerTitle,
  DrawerTrigger,
} from "@/components/ui/drawer";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { hasSessionHint } from "@/lib/auth-hint";
import { getAppUrl } from "@/lib/env";
import { cn } from "@/lib/utils";

const emptySubscribe = () => () => {};

interface PublicShellProps {
  children: React.ReactNode;
}

export function PublicShell({ children }: PublicShellProps) {
  const tNav = useTranslations("nav");
  const tFooter = useTranslations("footer");
  const [drawerOpen, setDrawerOpen] = React.useState(false);
  const hasSession = React.useSyncExternalStore(
    emptySubscribe,
    () => hasSessionHint(),
    () => false
  );

  const appUrl = getAppUrl();
  const currentYear = new Date().getFullYear();

  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground">
      <header className="sticky top-0 z-40 border-b border-border/80 bg-background/85 shadow-[0_1px_18px_-10px_rgba(59,130,246,0.2)] backdrop-blur-md">
        <ScrollProgress className="top-16 h-[2px] bg-gradient-to-r from-[#3B82F6] via-[#60A5FA] to-[#93C5FD]" />
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
          <div className="flex items-center gap-6">
            <Link href="/" className="shrink-0 focus-visible:outline-none">
              <KizovenLogo />
            </Link>

            <nav
              aria-label="Primary"
              className="hidden items-center gap-1 md:flex"
            >
              <DropdownMenu>
                <DropdownMenuTrigger
                  className={cn(
                    buttonVariants({ variant: "ghost", size: "sm" }),
                    "h-9 gap-1.5 rounded-full px-3.5 text-sm font-medium text-muted-foreground hover:text-foreground"
                  )}
                >
                  <span>{tNav("tools")}</span>
                  <ChevronDown className="size-3.5 opacity-70" />
                </DropdownMenuTrigger>
                <DropdownMenuContent
                  align="start"
                  sideOffset={8}
                  className="studio-surface w-72 rounded-2xl bg-popover p-1.5"
                >
                  <DropdownMenuItem
                    render={<Link href="/tools/video-clipper" />}
                    className="flex cursor-pointer items-start gap-3 rounded-xl p-2.5"
                  >
                    <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg bg-accent text-primary">
                      <Scissors className="size-4" />
                    </span>
                    <span className="flex flex-col gap-0.5">
                      <span className="text-sm font-semibold text-foreground">
                        {tNav("videoClipper")}
                      </span>
                      <span className="text-xs leading-snug text-muted-foreground">
                        {tNav("videoClipperDesc")}
                      </span>
                    </span>
                  </DropdownMenuItem>

                  <DropdownMenuItem
                    render={<Link href="/tools/image-upscaler" />}
                    className="flex cursor-pointer items-start gap-3 rounded-xl p-2.5"
                  >
                    <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg bg-accent text-primary">
                      <Sparkles className="size-4" />
                    </span>
                    <span className="flex flex-col gap-0.5">
                      <span className="text-sm font-semibold text-foreground">
                        {tNav("imageUpscaler")}
                      </span>
                      <span className="text-xs leading-snug text-muted-foreground">
                        {tNav("imageUpscalerDesc")}
                      </span>
                    </span>
                  </DropdownMenuItem>

                  <DropdownMenuSeparator />

                  <DropdownMenuItem
                    render={<Link href="/tools" />}
                    className="flex cursor-pointer items-center rounded-xl px-2.5 py-2 text-xs font-medium text-primary"
                  >
                    <span>{tNav("allTools")}</span>
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>

              <Link
                href="/pricing"
                className={cn(
                  buttonVariants({ variant: "ghost", size: "sm" }),
                  "h-9 rounded-full px-3.5 text-sm font-medium text-muted-foreground hover:text-foreground"
                )}
              >
                {tNav("pricing")}
              </Link>
            </nav>
          </div>

          {/* Desktop Right Actions — Capsule CTAs without arrows */}
          <div className="hidden items-center gap-2.5 md:flex">
            <ThemeToggle />
            {hasSession ? (
              <a
                href={appUrl}
                className={cn(
                  buttonVariants({ variant: "default", size: "default" }),
                  "cta-pill h-10 px-5 font-semibold hover:bg-[var(--primary-hover)]"
                )}
              >
                {tNav("openApp")}
              </a>
            ) : (
              <>
                <a
                  href={`${appUrl}/login`}
                  className={cn(
                    buttonVariants({ variant: "ghost", size: "default" }),
                    "h-10 rounded-full px-4 font-medium text-muted-foreground hover:text-foreground"
                  )}
                >
                  {tNav("signIn")}
                </a>
                <a
                  href={`${appUrl}/signup`}
                  className={cn(
                    buttonVariants({ variant: "default", size: "default" }),
                    "glow-pill h-10 px-5 font-semibold hover:bg-[var(--primary-hover)]"
                  )}
                >
                  {tNav("getStarted")}
                </a>
              </>
            )}
          </div>

          {/* Mobile Controls — Far Right away from Logo */}
          <div className="flex items-center gap-2 md:hidden">
            <ThemeToggle />
            <Drawer
              open={drawerOpen}
              onOpenChange={setDrawerOpen}
              swipeDirection="right"
            >
              <DrawerTrigger
                render={
                  <Button
                    type="button"
                    variant="outline"
                    size="icon"
                    aria-label={tNav("openMenu")}
                    className="rounded-full border-border/80 hover:border-primary/40"
                  />
                }
              >
                <Menu className="size-4 text-foreground" />
              </DrawerTrigger>
              <DrawerContent className="p-0">
                <DrawerHeader className="flex flex-row items-center justify-between border-b border-border px-5 py-4">
                  <DrawerTitle className="flex items-center">
                    <KizovenLogo size="sm" />
                  </DrawerTitle>
                  <DrawerClose
                    render={
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        aria-label={tNav("closeMenu")}
                        className="rounded-full"
                      />
                    }
                  >
                    <X className="size-4" />
                  </DrawerClose>
                </DrawerHeader>

                <div className="flex flex-1 flex-col gap-5 overflow-y-auto p-5">
                  <div className="flex flex-col gap-1.5">
                    <p className="px-2 text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                      {tNav("tools")}
                    </p>
                    <Link
                      href="/tools/video-clipper"
                      onClick={() => setDrawerOpen(false)}
                      className="flex items-center gap-3 rounded-xl px-2.5 py-2.5 text-sm font-medium transition-colors hover:bg-muted"
                    >
                      <Scissors className="size-4 text-primary" />
                      <span>{tNav("videoClipper")}</span>
                    </Link>
                    <Link
                      href="/tools/image-upscaler"
                      onClick={() => setDrawerOpen(false)}
                      className="flex items-center gap-3 rounded-xl px-2.5 py-2.5 text-sm font-medium transition-colors hover:bg-muted"
                    >
                      <Sparkles className="size-4 text-primary" />
                      <span>{tNav("imageUpscaler")}</span>
                    </Link>
                    <Link
                      href="/tools"
                      onClick={() => setDrawerOpen(false)}
                      className="flex items-center rounded-xl px-2.5 py-2 text-sm text-primary transition-colors hover:bg-muted"
                    >
                      {tNav("allTools")}
                    </Link>
                  </div>

                  <div className="border-t border-border pt-4">
                    <Link
                      href="/pricing"
                      onClick={() => setDrawerOpen(false)}
                      className="flex items-center rounded-xl px-2.5 py-2.5 text-sm font-medium transition-colors hover:bg-muted"
                    >
                      {tNav("pricing")}
                    </Link>
                  </div>

                  <div className="mt-auto flex flex-col gap-2.5 border-t border-border pt-5">
                    {hasSession ? (
                      <a
                        href={appUrl}
                        className={cn(
                          buttonVariants({ variant: "default", size: "lg" }),
                          "cta-pill h-10 w-full font-semibold hover:bg-[var(--primary-hover)]"
                        )}
                      >
                        {tNav("openApp")}
                      </a>
                    ) : (
                      <>
                        <a
                          href={`${appUrl}/signup`}
                          className={cn(
                            buttonVariants({ variant: "default", size: "lg" }),
                            "cta-pill h-10 w-full font-semibold hover:bg-[var(--primary-hover)]"
                          )}
                        >
                          {tNav("getStarted")}
                        </a>
                        <a
                          href={`${appUrl}/login`}
                          className={cn(
                            buttonVariants({ variant: "outline", size: "lg" }),
                            "h-10 w-full rounded-full border-border/80 font-medium"
                          )}
                        >
                          {tNav("signIn")}
                        </a>
                      </>
                    )}
                  </div>
                </div>
              </DrawerContent>
            </Drawer>
          </div>
        </div>
      </header>

      <main className="flex-1">{children}</main>

      <footer className="border-t border-border/80 bg-background">
        <div className="mx-auto max-w-6xl px-4 py-12 sm:px-6">
          <div className="grid gap-10 md:grid-cols-4">
            <div className="flex flex-col gap-3">
              <Link href="/" className="w-fit">
                <KizovenLogo />
              </Link>
              <p className="max-w-xs text-sm leading-relaxed text-muted-foreground">
                {tFooter("tagline")}
              </p>
            </div>

            <div className="flex flex-col gap-2.5 text-sm">
              <p className="font-semibold text-foreground">
                {tFooter("toolsHeading")}
              </p>
              <Link
                href="/tools/video-clipper"
                className="text-muted-foreground transition-colors hover:text-primary"
              >
                {tNav("videoClipper")}
              </Link>
              <Link
                href="/tools/image-upscaler"
                className="text-muted-foreground transition-colors hover:text-primary"
              >
                {tNav("imageUpscaler")}
              </Link>
              <Link
                href="/tools"
                className="text-muted-foreground transition-colors hover:text-primary"
              >
                {tNav("allTools")}
              </Link>
            </div>

            <div className="flex flex-col gap-2.5 text-sm">
              <p className="font-semibold text-foreground">
                {tFooter("productHeading")}
              </p>
              <Link
                href="/pricing"
                className="text-muted-foreground transition-colors hover:text-primary"
              >
                {tNav("pricing")}
              </Link>
              <Link
                href="/contact"
                className="text-muted-foreground transition-colors hover:text-primary"
              >
                {tFooter("contact")}
              </Link>
            </div>

            <div className="flex flex-col gap-2.5 text-sm">
              <p className="font-semibold text-foreground">
                {tFooter("legalHeading")}
              </p>
              <Link
                href="/legal/terms"
                className="text-muted-foreground transition-colors hover:text-primary"
              >
                {tFooter("terms")}
              </Link>
              <Link
                href="/legal/privacy"
                className="text-muted-foreground transition-colors hover:text-primary"
              >
                {tFooter("privacy")}
              </Link>
              <Link
                href="/legal/refund"
                className="text-muted-foreground transition-colors hover:text-primary"
              >
                {tFooter("refund")}
              </Link>
            </div>
          </div>

          <div className="mt-10 border-t border-border/70 pt-6 text-xs text-muted-foreground">
            {tFooter("copyright", { year: currentYear })}
          </div>
        </div>
      </footer>
    </div>
  );
}
