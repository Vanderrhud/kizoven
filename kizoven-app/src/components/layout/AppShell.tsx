"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  ChevronLeft,
  ChevronRight,
  Coins,
  FolderOpen,
  LogOut,
  Menu,
  Scissors,
  UserRound,
  X,
} from "lucide-react";
import { useTranslations } from "next-intl";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { KizovenLogo } from "@/components/brand/KizovenLogo";
import { LocaleSwitcher } from "@/components/layout/LocaleSwitcher";
import { ThemeSwitcher } from "@/components/layout/ThemeSwitcher";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

const SIDEBAR_STORAGE_KEY = "kizoven_sidebar_collapsed";
const SIDEBAR_CHANGE_EVENT = "kizoven-sidebar-change";

function subscribeSidebarState(callback: () => void) {
  window.addEventListener("storage", callback);
  window.addEventListener(SIDEBAR_CHANGE_EVENT, callback);
  return () => {
    window.removeEventListener("storage", callback);
    window.removeEventListener(SIDEBAR_CHANGE_EVENT, callback);
  };
}

function getSidebarSnapshot(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function setSidebarCollapsed(next: boolean) {
  try {
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, next ? "1" : "0");
    window.dispatchEvent(new Event(SIDEBAR_CHANGE_EVENT));
  } catch {
    // Ignore storage access errors
  }
}

interface NavItem {
  href: string;
  key: "clipper" | "assets" | "billing" | "account";
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
}

const NAV_ITEMS: NavItem[] = [
  { href: "/clipper", key: "clipper", icon: Scissors },
  { href: "/assets", key: "assets", icon: FolderOpen },
  { href: "/billing", key: "billing", icon: Coins },
  { href: "/account", key: "account", icon: UserRound },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const tNav = useTranslations("nav");
  const tHeader = useTranslations("header");
  const tAvatar = useTranslations("avatar");
  const { status, user, billing, signOut, signingOut } = useAuthSession();

  const collapsed = React.useSyncExternalStore(
    subscribeSidebarState,
    getSidebarSnapshot,
    () => false
  );
  const [openMenuPath, setOpenMenuPath] = React.useState<string | null>(null);
  const mobileOpen = openMenuPath === pathname;

  function setMobileOpen(open: boolean) {
    setOpenMenuPath(open ? pathname : null);
  }

  function toggleCollapsed() {
    setSidebarCollapsed(!collapsed);
  }

  const activeNav =
    NAV_ITEMS.find((item) => pathname.startsWith(item.href)) ?? NAV_ITEMS[0];

  const creditText =
    typeof billing?.balance === "number"
      ? billing.balance.toLocaleString("en-US")
      : "--";

  const userInitials = user?.name
    ? user.name
        .split(/\s+/)
        .slice(0, 2)
        .map((p) => p[0]?.toUpperCase() ?? "")
        .join("")
    : "KZ";

  return (
    <div className="flex min-h-dvh w-full bg-background text-foreground">
      {/* Desktop & Tablet Left Control Rail / Sidebar */}
      <aside
        aria-label={tNav("workspaceLabel")}
        className={cn(
          "sticky top-0 hidden h-dvh shrink-0 flex-col border-r border-border bg-surface-1 transition-[width] duration-[180ms] ease-[var(--ease-standard)] md:flex",
          collapsed ? "w-[64px]" : "w-[64px] xl:w-[224px]"
        )}
      >
        {/* Brand Slot (56px height aligned with Global Header) */}
        <div
          className={cn(
            "flex h-14 shrink-0 items-center border-b border-border px-3",
            collapsed ? "justify-center" : "justify-center xl:justify-between"
          )}
        >
          <Link
            href="/clipper"
            className="inline-flex items-center rounded-[4px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-border-selected"
          >
            <KizovenLogo compact={collapsed} className="hidden xl:inline-flex" />
            <KizovenLogo compact className="xl:hidden" />
          </Link>
        </div>

        {/* 4 Navigation Items */}
        <nav className="flex flex-1 flex-col gap-1.5 p-2.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = pathname.startsWith(item.href);
            const label = tNav(item.key);

            const linkEl = (
              <Link
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "font-control relative flex h-10 items-center gap-2.5 rounded-[6px] border px-2.5 text-[14px] leading-[20px] font-bold transition-colors",
                  collapsed
                    ? "justify-center px-0"
                    : "justify-center px-0 xl:justify-start xl:px-3",
                  active
                    ? "border-border-selected bg-surface-2 text-foreground"
                    : "border-transparent text-muted-foreground hover:bg-surface-2 hover:text-foreground"
                )}
              >
                {active && (
                  <span
                    aria-hidden="true"
                    className="absolute top-1.5 bottom-1.5 left-0 w-[3px] rounded-r-[2px] bg-primary-emphasis"
                  />
                )}
                <Icon
                  className={cn(
                    "size-5 shrink-0",
                    active ? "text-primary-emphasis" : "text-muted-foreground"
                  )}
                  strokeWidth={1.75}
                />
                <span
                  className={cn(
                    "truncate",
                    collapsed ? "hidden" : "hidden xl:inline"
                  )}
                >
                  {label}
                </span>
              </Link>
            );

            return (
              <Tooltip key={item.href}>
                <TooltipTrigger render={linkEl} />
                <TooltipContent
                  side="right"
                  className={cn(!collapsed && "xl:hidden")}
                >
                  {label}
                </TooltipContent>
              </Tooltip>
            );
          })}
        </nav>

        {/* Bottom Collapse Toggle (Desktop >= 1280px) */}
        <div className="hidden border-t border-border p-2.5 xl:block">
          <Button
            type="button"
            variant="ghost"
            size={collapsed ? "icon-sm" : "sm"}
            onClick={toggleCollapsed}
            aria-label={
              collapsed ? tNav("expandSidebar") : tNav("collapseSidebar")
            }
            className={cn("w-full", !collapsed && "justify-between")}
          >
            {!collapsed && (
              <span className="font-mono-tabular text-[11px] font-medium text-muted-foreground">
                RAIL 64PX
              </span>
            )}
            {collapsed ? (
              <ChevronRight className="size-4" strokeWidth={1.75} />
            ) : (
              <ChevronLeft className="size-4" strokeWidth={1.75} />
            )}
          </Button>
        </div>
      </aside>

      {/* Mobile Navigation Drawer Overlay (<= 767px) */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 md:hidden" role="dialog" aria-modal="true">
          <div
            className="fixed inset-0 bg-black/48"
            onClick={() => setMobileOpen(false)}
          />
          <div className="fixed inset-y-0 left-0 flex w-[min(320px,calc(100vw-32px))] flex-col border-r border-border bg-surface-1 shadow-[var(--elevation-4)]">
            <div className="flex h-14 items-center justify-between border-b border-border px-4">
              <KizovenLogo />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label={tNav("closeMenu")}
                onClick={() => setMobileOpen(false)}
              >
                <X className="size-5" strokeWidth={1.75} />
              </Button>
            </div>
            <nav className="flex flex-1 flex-col gap-1.5 p-3">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const active = pathname.startsWith(item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    onClick={() => setMobileOpen(false)}
                    className={cn(
                      "font-control relative flex min-h-11 items-center gap-3 rounded-[6px] border px-3 text-[14px] font-bold transition-colors",
                      active
                        ? "border-border-selected bg-surface-2 text-foreground"
                        : "border-transparent text-muted-foreground hover:bg-surface-2 hover:text-foreground"
                    )}
                  >
                    {active && (
                      <span
                        aria-hidden="true"
                        className="absolute top-2 bottom-2 left-0 w-[3px] rounded-r-[2px] bg-primary-emphasis"
                      />
                    )}
                    <Icon
                      className={cn(
                        "size-5 shrink-0",
                        active ? "text-primary-emphasis" : "text-muted-foreground"
                      )}
                      strokeWidth={1.75}
                    />
                    <span>{tNav(item.key)}</span>
                  </Link>
                );
              })}
            </nav>
            <div className="flex items-center justify-between gap-2 border-t border-border p-3">
              <LocaleSwitcher />
              <ThemeSwitcher />
            </div>
          </div>
        </div>
      )}

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Global Sticky Header — 56px */}
        <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center justify-between gap-2 border-b border-border bg-surface-1 px-3 sm:px-6">
          {/* Left: Mobile Menu + Tool Breadcrumb */}
          <div className="flex min-w-0 items-center gap-2 sm:gap-3">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={tNav("openMenu")}
              onClick={() => setMobileOpen(true)}
              className="md:hidden"
            >
              <Menu className="size-5" strokeWidth={1.75} />
            </Button>
            <div className="flex min-w-0 items-center gap-2">
              <span className="hidden font-mono-tabular text-[11px] font-medium tracking-[0.06em] text-muted-foreground uppercase sm:inline">
                KZ-02 /
              </span>
              <span className="font-control truncate text-[14px] leading-[20px] font-bold text-foreground">
                {tNav(activeNav.key)}
              </span>
            </div>
          </div>

          {/* Right: Credits Chip (links to Billing, never Buy) + Switchers + Account */}
          <div className="flex shrink-0 items-center gap-2 sm:gap-3">
            <Link
              href="/billing"
              aria-label={tHeader("creditsAria")}
              className="inline-flex h-9 max-sm:h-10 items-center gap-1.5 rounded-[6px] border border-border-strong bg-surface-2 px-2.5 text-[13px] transition-colors hover:bg-surface-3"
            >
              <Coins
                className="size-4 text-primary-emphasis"
                strokeWidth={1.75}
              />
              <span className="font-mono-tabular font-semibold text-foreground">
                {creditText}
              </span>
              <span className="font-mono-tabular text-[11px] font-medium text-muted-foreground">
                {tHeader("creditsUnit")}
              </span>
            </Link>

            <div className="hidden items-center gap-2 sm:flex">
              <LocaleSwitcher />
              <ThemeSwitcher compact />
            </div>

            {status === "authenticated" && user ? (
              <DropdownMenu>
                <DropdownMenuTrigger
                  render={
                    <button
                      type="button"
                      className="inline-flex h-9 max-sm:h-10 cursor-pointer items-center gap-2 rounded-[6px] border border-border-strong bg-surface-1 px-2.5 text-[13px] font-medium text-foreground transition-colors hover:bg-surface-2"
                    >
                      <span className="font-mono-tabular inline-flex size-6 items-center justify-center rounded-full bg-graphite text-[11px] font-semibold text-graphite-foreground">
                        {userInitials}
                      </span>
                      <span className="hidden max-w-[120px] truncate md:inline">
                        {user.name}
                      </span>
                    </button>
                  }
                />
                <DropdownMenuContent align="end" className="w-48">
                  <DropdownMenuItem render={<Link href="/account" />}>
                    {tAvatar("account")}
                  </DropdownMenuItem>
                  <DropdownMenuItem render={<Link href="/billing" />}>
                    {tAvatar("billing")}
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    disabled={signingOut}
                    onClick={() => void signOut()}
                    className="text-status-error"
                  >
                    <LogOut className="size-4" strokeWidth={1.75} />
                    <span>{tAvatar("signOut")}</span>
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            ) : (
              <Link
                href="/login"
                className="font-control kz-keycap inline-flex h-9 max-sm:h-10 items-center rounded-[6px] border border-[#1d2028] bg-graphite px-3 text-[12px] font-bold text-graphite-foreground hover:bg-graphite-hover"
              >
                {tHeader("signIn")}
              </Link>
            )}
          </div>
        </header>

        {/* Scrollable Workspace Content */}
        <main className="min-w-0 flex-1">
          <div className="mx-auto w-full max-w-[1440px] px-4 py-6 sm:px-6">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
