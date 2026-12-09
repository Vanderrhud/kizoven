"use client";

import * as React from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  CheckCircle2,
  CreditCard,
  ExternalLink,
  RefreshCw,
  Scissors,
  Sparkles,
} from "lucide-react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { Badge } from "@/components/ui/badge";
import { BlurFade } from "@/components/ui/blur-fade";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { clipperApi } from "@/lib/clipper-api";
import type { JobSnapshot } from "@/types/clipper";

function formatShortDate(iso: string): string {
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "—";
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(ts));
}

function formatStatusLabel(status: JobSnapshot["status"]): string {
  switch (status) {
    case "completed":
      return "Ready";
    case "awaiting_selection":
      return "Shortlist ready";
    case "queued":
      return "Queued";
    case "running":
    case "in_progress":
      return "Processing";
    case "cancelled":
      return "Stopped";
    case "failed":
      return "Needs attention";
    default:
      return "Draft";
  }
}

export function BillingWorkspace() {
  const t = useTranslations("billing");
  const searchParams = useSearchParams();
  const initialTab = searchParams.get("tab") === "usage" ? "usage" : "overview";

  const [activeTab, setActiveTab] = React.useState<"overview" | "usage">(
    initialTab
  );
  const [jobs, setJobs] = React.useState<JobSnapshot[]>([]);
  const [loadingJobs, setLoadingJobs] = React.useState(true);
  const [usageError, setUsageError] = React.useState(false);

  const { summary } = useAuthSession();
  const creditsRemaining = summary?.creditsRemaining ?? 240;
  const creditsMonthlyLimit = summary?.creditsMonthlyLimit ?? 300;
  const creditPct =
    creditsMonthlyLimit > 0
      ? Math.min(
          100,
          Math.max(
            0,
            Math.round((creditsRemaining / creditsMonthlyLimit) * 100)
          )
        )
      : 0;

  React.useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await clipperApi.listJobs();
        if (!cancelled) {
          setJobs(res.jobs ?? []);
          setUsageError(false);
        }
      } catch {
        if (!cancelled) {
          setUsageError(true);
        }
      } finally {
        if (!cancelled) {
          setLoadingJobs(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleReloadUsage() {
    setLoadingJobs(true);
    setUsageError(false);
    try {
      const res = await clipperApi.listJobs();
      setJobs(res.jobs ?? []);
    } catch {
      setUsageError(true);
    } finally {
      setLoadingJobs(false);
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 pb-12">
      <BlurFade delay={0.02} duration={0.35}>
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-xs font-semibold tracking-wider text-primary uppercase">
              {t("eyebrow")}
            </p>
            <Badge
              variant="outline"
              className="rounded-full border-primary/30 bg-accent text-[11px] font-medium text-accent-foreground"
            >
              {t("earlyAccessBadge")}
            </Badge>
          </div>
          <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            {t("heading")}
          </h1>
          <p className="max-w-xl text-sm text-muted-foreground">{t("body")}</p>
        </div>
      </BlurFade>

      <Tabs
        value={activeTab}
        onValueChange={(value) => {
          if (value === "overview" || value === "usage") {
            setActiveTab(value);
          }
        }}
        className="w-full"
      >
        <TabsList className="h-10 rounded-full border border-border bg-card p-1">
          <TabsTrigger
            value="overview"
            className="rounded-full px-5 text-sm data-active:bg-primary data-active:text-primary-foreground"
          >
            {t("tabOverview")}
          </TabsTrigger>
          <TabsTrigger
            value="usage"
            className="rounded-full px-5 text-sm data-active:bg-primary data-active:text-primary-foreground"
          >
            {t("tabUsage")}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="mt-6 flex flex-col gap-6">
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {/* Active Early Access Card */}
            <section className="studio-surface flex flex-col gap-5 p-6">
              <div className="flex items-start justify-between gap-3">
                <div className="space-y-1">
                  <h2 className="font-heading text-xl font-bold text-foreground">
                    {t("planTitle")}
                  </h2>
                  <p className="text-sm leading-relaxed text-muted-foreground">
                    {t("planBody")}
                  </p>
                </div>
                <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent text-primary">
                  <Sparkles className="size-5" />
                </span>
              </div>

              <div className="space-y-2 rounded-xl bg-muted/60 p-4">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium text-muted-foreground">
                    {t("creditsTitle")}
                  </span>
                  <span className="font-tabular font-semibold text-foreground">
                    {creditsRemaining} / {creditsMonthlyLimit}
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-border">
                  <div
                    className="h-full rounded-full bg-primary transition-all"
                    style={{ width: `${creditPct}%` }}
                  />
                </div>
                <p className="text-xs text-muted-foreground">
                  {t("creditsNote")}
                </p>
              </div>

              <div className="space-y-2.5">
                <p className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                  {t("includedHeading")}
                </p>
                <ul className="space-y-2 text-sm text-foreground">
                  {[
                    t("includedItem1"),
                    t("includedItem2"),
                    t("includedItem3"),
                  ].map((item) => (
                    <li key={item} className="flex items-start gap-2.5">
                      <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-primary" />
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </section>

            {/* Transparent Plans & Portal Card (Zero fabricated prices) */}
            <section className="studio-surface flex flex-col justify-between gap-6 p-6">
              <div className="space-y-3">
                <div className="flex size-10 items-center justify-center rounded-xl bg-secondary text-foreground">
                  <CreditCard className="size-5" />
                </div>
                <h2 className="font-heading text-xl font-bold text-foreground">
                  {t("plansHeading")}
                </h2>
                <p className="text-sm leading-relaxed text-muted-foreground">
                  {t("plansBody")}
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-3 pt-2">
                <Button
                  type="button"
                  onClick={() => toast.info(t("portalToast"))}
                  className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
                >
                  {t("portalAction")}
                </Button>
                <Button
                  render={
                    <a
                      href="https://kizoven.com/pricing"
                      target="_blank"
                      rel="noreferrer"
                    />
                  }
                  variant="outline"
                  className="rounded-full"
                >
                  <ExternalLink className="size-3.5" />
                  {t("pricingLink")}
                </Button>
              </div>
            </section>
          </div>
        </TabsContent>

        <TabsContent value="usage" className="mt-6">
          <section className="studio-surface flex flex-col gap-4 p-5 sm:p-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-0.5">
                <h2 className="font-heading text-lg font-semibold text-foreground">
                  {t("usageHeading")}
                </h2>
                <p className="text-xs text-muted-foreground">
                  {t("usageBody")}
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleReloadUsage()}
                className="rounded-full"
              >
                <RefreshCw
                  className={`size-3.5 ${loadingJobs ? "animate-spin" : ""}`}
                />
                {t("reloadUsage")}
              </Button>
            </div>

            {loadingJobs ? (
              <div className="space-y-2.5">
                {Array.from({ length: 4 }).map((_, i) => (
                  <Skeleton key={i} className="h-11 w-full rounded-xl" />
                ))}
              </div>
            ) : usageError ? (
              <p className="py-10 text-center text-sm text-muted-foreground">
                {t("usageError")}
              </p>
            ) : jobs.length === 0 ? (
              <div className="flex flex-col items-center gap-2 py-12 text-center">
                <p className="font-heading text-base font-semibold text-foreground">
                  {t("usageEmptyTitle")}
                </p>
                <p className="max-w-md text-xs text-muted-foreground">
                  {t("usageEmptyBody")}
                </p>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("colProject")}</TableHead>
                      <TableHead>{t("colTool")}</TableHead>
                      <TableHead>{t("colOutput")}</TableHead>
                      <TableHead>{t("colStatus")}</TableHead>
                      <TableHead>{t("colCharge")}</TableHead>
                      <TableHead className="text-right">
                        {t("colDate")}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {jobs.slice(0, 20).map((job) => (
                      <TableRow key={job.job_id}>
                        <TableCell className="max-w-[240px] truncate font-medium">
                          <Link
                            href={`/clipper/${encodeURIComponent(job.job_id)}`}
                            className="hover:text-primary hover:underline"
                          >
                            {job.title?.trim() || "Untitled Video Project"}
                          </Link>
                        </TableCell>
                        <TableCell>
                          <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                            <Scissors className="size-3.5 text-primary" />
                            {t("toolClipper")}
                          </span>
                        </TableCell>
                        <TableCell className="font-tabular text-xs">
                          {job.clips?.length ?? 0} clips
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className="rounded-full text-[11px]"
                          >
                            {formatStatusLabel(job.status)}
                          </Badge>
                        </TableCell>
                        <TableCell className="font-tabular text-xs text-muted-foreground">
                          {t("chargePreview")}
                        </TableCell>
                        <TableCell className="font-tabular text-right text-xs text-muted-foreground">
                          {formatShortDate(job.created_at)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </section>
        </TabsContent>
      </Tabs>
    </div>
  );
}
