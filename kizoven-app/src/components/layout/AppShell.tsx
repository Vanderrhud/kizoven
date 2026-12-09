"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  FolderOpen,
  Home,
  Loader2,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Scissors,
  Sparkles,
  X,
} from "lucide-react";
import { LayoutGroup, motion } from "motion/react";
import { useTranslations } from "next-intl";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { KizovenLogo } from "@/components/brand/KizovenLogo";
import { UserAvatarMenu } from "@/components/layout/UserAvatarMenu";
import { Button } from "@/components/ui/button";
import {
  Drawer,
  DrawerClose,
  DrawerContent,
  DrawerHeader,
  DrawerTitle,
  DrawerTrigger,
} from "@/components/ui/drawer";
import type { WorkspaceSessionSummary } from "@/lib/workspace-adapter";
import { cn } from "@/lib/utils";

interface NavItemConfig {
  href: string;
  labelKey: "home" | "videoClipper" | "imageUpscaler" | "assets";
  icon: React.ComponentType<{ className?: string }>;
  matchExact?: boolean;
}

const PRIMARY_NAV: NavItemConfig[] = [
  { href: "/", labelKey: "home", icon: Home, matchExact: true },
];

const TOOLS_NAV: NavItemConfig[] = [
  { href: "/clipper", labelKey: "videoClipper", icon: Scissors },
  { href: "/upscaler", labelKey: "imageUpscaler", icon: Sparkles },
];

const WORKSPACE_NAV: NavItemConfig[] = [
  { href: "/assets", labelKey: "assets", icon: FolderOpen },
];

function isRouteActive(pathname: string, item: NavItemConfig): boolean {
  if (item.matchExact) {
    return pathname === item.href;
  }
  return pathname === item.href || pathname.startsWith(`${item.href}/`);
}

interface SidebarContentProps {
  pathname: string;
  summary: WorkspaceSessionSummary;
  onSignOut: () => void | Promise<void>;
  signingOut: boolean;
  onNavigate?: () => void;
  onCollapseDesktop?: () => void;
  layoutNamespace: string;
}

function SidebarContent({
  pathname,
  summary,
  onSignOut,
  signingOut,
  onNavigate,
  onCollapseDesktop,
  layoutNamespace,
}: SidebarContentProps) {
  const tNav = useTranslations("nav");
  const tCredits = useTranslations("credits");
  const tJob = useTranslations("jobIndicator");

  const creditPct =
    summary.creditsMonthlyLimit > 0
      ? Math.min(
          100,
          Math.max(
            0,
            Math.round(
              (summary.creditsRemaining / summary.creditsMonthlyLimit) * 100
            )
          )
        )
      : 0;

  function renderNavLink(item: NavItemConfig) {
    const active = isRouteActive(pathname, item);
    const Icon = item.icon;
    return (
      <Link
        key={item.href}
        href={item.href}
        onClick={onNavigate}
        className={cn(
          "relative flex items-center gap-2.5 rounded-xl px-3 py-2.5 text-sm font-medium transition-colors",
          active
            ? "text-sidebar-accent-foreground"
            : "text-muted-foreground hover:bg-muted/70 hover:text-foreground"
        )}
      >
        {active && (
          <motion.span
            layoutId={`${layoutNamespace}-active-nav`}
            transition={{ type: "spring", stiffness: 420, damping: 32 }}
            className="absolute inset-0 rounded-xl border border-primary/25 bg-sidebar-accent shadow-[0_0_14px_-6px_rgba(59,130,246,0.35)]"
          />
        )}
        <Icon
          className={cn(
            "relative z-10 size-4 shrink-0",
            active ? "text-primary" : "text-muted-foreground"
          )}
        />
        <span className="relative z-10 truncate">{tNav(item.labelKey)}</span>
      </Link>
    );
  }

  return (
    <div className="flex h-full w-full flex-col gap-5 p-4 lg:w-64">
      {/* Clean standalone Logo row — no sidebar toggle button beside the logo */}
      <div className="hidden items-center px-1.5 pt-1 lg:flex">
        <Link href="/" onClick={onNavigate}>
          <KizovenLogo />
        </Link>
      </div>

      <LayoutGroup id={layoutNamespace}>
        <nav
          aria-label="Workspace"
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          <div className="flex flex-col gap-1">
            {PRIMARY_NAV.map(renderNavLink)}
          </div>

          <div className="flex flex-col gap-1">
            <p className="px-3 pb-1 text-[11px] font-semibold tracking-wider text-muted-foreground uppercase">
              {tNav("toolsGroup")}
            </p>
            {TOOLS_NAV.map(renderNavLink)}
          </div>

          <div className="flex flex-col gap-1">
            <p className="px-3 pb-1 text-[11px] font-semibold tracking-wider text-muted-foreground uppercase">
              {tNav("workspaceGroup")}
            </p>
            {WORKSPACE_NAV.map(renderNavLink)}
          </div>
        </nav>
      </LayoutGroup>

      <div className="mt-auto flex flex-col gap-3">
        {summary.activeJob && (
          <Link
            href={`/clipper/${summary.activeJob.id}`}
            onClick={onNavigate}
            className="flex items-center gap-2.5 rounded-xl border border-primary/25 bg-accent px-3 py-2.5 text-xs"
          >
            <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-medium text-foreground">
                {tJob("activeLabel", { pct: summary.activeJob.progressPct })}
              </span>
              <span className="block truncate text-[11px] text-primary">
                {tJob("open")}
              </span>
            </span>
          </Link>
        )}

        {/* Clean Progress Line */}
        <Link
          href="/billing"
          onClick={onNavigate}
          className="group flex flex-col gap-2 px-1.5 py-1 transition-opacity hover:opacity-85"
        >
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium text-muted-foreground">
              {tCredits("label")}
            </span>
            <span className="font-tabular font-semibold text-foreground">
              {tCredits("ratio", {
                remaining: summary.creditsRemaining,
                total: summary.creditsMonthlyLimit,
              })}
            </span>
          </div>
          <div className="h-1 w-full overflow-hidden rounded-full bg-border">
            <div
              className="h-full rounded-full bg-primary shadow-[0_0_10px_rgba(59,130,246,0.65)] transition-all"
              style={{ width: `${creditPct}%` }}
            />
          </div>
          <span className="text-[11px] font-medium text-primary">
            {tCredits("upgrade")}
          </span>
        </Link>

        {/* Desktop collapse control placed cleanly away from Logo */}
        {onCollapseDesktop && (
          <div className="hidden lg:block">
            <button
              type="button"
              onClick={onCollapseDesktop}
              className="flex w-full items-center gap-2 rounded-xl border border-border/80 bg-background/50 px-3 py-2 text-xs font-medium text-muted-foreground transition-colors hover:border-primary/35 hover:text-foreground"
            >
              <PanelLeftClose className="size-3.5 text-primary" />
              <span>{tNav("collapseSidebar")}</span>
            </button>
          </div>
        )}

        <div className="border-t border-sidebar-border pt-2.5">
          <UserAvatarMenu
            summary={summary}
            onSignOut={onSignOut}
            signingOut={signingOut}
          />
        </div>
      </div>
    </div>
  );
}

interface AppShellProps {
  children: React.ReactNode;
}

export function AppShell({ children }: AppShellProps) {
  const pathname = usePathname();
  const tNav = useTranslations("nav");
  const [sidebarOpen, setSidebarOpen] = React.useState(true);
  const [drawerOpen, setDrawerOpen] = React.useState(false);

  const { summary, signOut, signingOut } = useAuthSession();

  if (!summary) {
    return null;
  }

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      {/* Desktop Collapsible Sidebar with subtle Azure edge glow */}
      <aside
        aria-hidden={!sidebarOpen}
        className={cn(
          "sticky top-0 hidden h-screen shrink-0 overflow-hidden bg-sidebar transition-[width,opacity] duration-200 ease-out lg:block",
          sidebarOpen
            ? "w-64 border-r border-sidebar-border opacity-100 shadow-[1px_0_20px_-10px_rgba(59,130,246,0.2)]"
            : "pointer-events-none w-0 border-r-0 opacity-0"
        )}
      >
        <SidebarContent
          pathname={pathname}
          summary={summary}
          onSignOut={signOut}
          signingOut={signingOut}
          onCollapseDesktop={() => setSidebarOpen(false)}
          layoutNamespace="desktop-sidebar"
        />
      </aside>

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Desktop Re-Expand Bar: Logo alone on Left, Avatar + Sidebar Toggle on Far Right */}
        {!sidebarOpen && (
          <header className="sticky top-0 z-30 hidden h-14 items-center justify-between border-b border-border/80 bg-background/90 px-6 shadow-[0_1px_18px_-10px_rgba(59,130,246,0.2)] backdrop-blur-md lg:flex">
            <Link href="/">
              <KizovenLogo size="sm" />
            </Link>

            <div className="flex items-center gap-2">
              <UserAvatarMenu
                summary={summary}
                onSignOut={signOut}
                signingOut={signingOut}
                compact
              />
              <Button
                type="button"
                variant="outline"
                size="icon"
                aria-label={tNav("expandSidebar")}
                onClick={() => setSidebarOpen(true)}
                className="rounded-full border-border/80 hover:border-primary/40"
              >
                <PanelLeftOpen className="size-4 text-foreground" />
              </Button>
            </div>
          </header>
        )}

        {/* Mobile Top Bar: Logo alone on Left, Avatar + Slide-Out Drawer Trigger on Far Right */}
        <header className="sticky top-0 z-40 flex h-14 items-center justify-between gap-2 border-b border-border/80 bg-background/90 px-4 shadow-[0_1px_18px_-10px_rgba(59,130,246,0.2)] backdrop-blur-md lg:hidden">
          <Link href="/">
            <KizovenLogo size="sm" />
          </Link>

          <div className="flex items-center gap-2">
            <UserAvatarMenu
              summary={summary}
              onSignOut={signOut}
              signingOut={signingOut}
              compact
            />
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
              <DrawerContent className="bg-sidebar p-0">
                <DrawerHeader className="flex flex-row items-center justify-between border-b border-sidebar-border px-4 py-3.5">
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
                <div className="min-h-0 flex-1 overflow-y-auto">
                  <SidebarContent
                    pathname={pathname}
                    summary={summary}
                    onSignOut={signOut}
                    signingOut={signingOut}
                    onNavigate={() => setDrawerOpen(false)}
                    layoutNamespace="mobile-drawer"
                  />
                </div>
              </DrawerContent>
            </Drawer>
          </div>
        </header>

        <main className="min-w-0 flex-1">{children}</main>
      </div>
    </div>
  );
}
