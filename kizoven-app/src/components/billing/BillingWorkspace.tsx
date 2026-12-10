"use client";

import * as React from "react";
import { Coins } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { BlurFade } from "@/components/ui/blur-fade";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { fetchBillingLedger, type BillingLedgerPage } from "@/lib/billing-api";

export function BillingWorkspace() {
  const { user } = useAuthSession();
  return user ? <BillingHistory key={user.user_id} /> : null;
}

function BillingHistory() {
  const t = useTranslations("billing");
  const format = useFormatter();
  const { billing, billingError, refreshBilling } = useAuthSession();
  const [ledger, setLedger] = React.useState<BillingLedgerPage | null>(null);
  const [ledgerError, setLedgerError] = React.useState(false);
  const [loadingPage, setLoadingPage] = React.useState(false);
  const ledgerRequest = React.useRef<AbortController | null>(null);

  const loadLedger = React.useCallback((cursor?: string) => {
    if (ledgerRequest.current) return;
    const request = new AbortController();
    ledgerRequest.current = request;
    void fetchBillingLedger({ cursor }, { signal: request.signal })
      .then(
        (page) => {
          if (request.signal.aborted) return;
          setLedger((previous) => ({
            entries:
              cursor !== undefined && previous
                ? [...previous.entries, ...page.entries]
                : page.entries,
            next_cursor: page.next_cursor,
          }));
          setLedgerError(false);
        },
        () => {
          if (!request.signal.aborted) setLedgerError(true);
        }
      )
      .finally(() => {
        if (!request.signal.aborted) {
          ledgerRequest.current = null;
          setLoadingPage(false);
        }
      });
  }, []);

  React.useEffect(() => {
    refreshBilling();
    loadLedger();

    return () => {
      ledgerRequest.current?.abort();
      ledgerRequest.current = null;
    };
  }, [loadLedger, refreshBilling]);

  function handleLoadPage() {
    setLedgerError(false);
    setLoadingPage(true);
    loadLedger(ledger?.next_cursor ?? undefined);
  }

  function formatReason(reason: string) {
    switch (reason) {
      case "analysis":
      case "analysis_refund":
        return t("reasonAnalysis");
      case "render":
      case "render_refund":
        return t("reasonRender");
      case "rerender":
      case "rerender_refund":
        return t("reasonRerender");
      default:
        return reason;
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-4 py-10 sm:px-8 sm:py-12">
      <BlurFade delay={0.02} duration={0.35}>
        <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
          {t("heading")}
        </h1>
      </BlurFade>

      <section className="studio-surface flex flex-col gap-4 p-5 sm:p-6">
        <div className="flex items-center gap-3">
          <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent text-primary">
            <Coins aria-hidden="true" className="size-5" />
          </span>
          <h2 className="font-heading text-lg font-semibold text-foreground">
            {t("balanceHeading")}
          </h2>
        </div>
        {billing ? (
          <p className="font-tabular text-3xl font-bold text-foreground">
            {format.number(billing.balance)}
          </p>
        ) : billingError ? (
          <div className="flex flex-wrap items-center gap-3">
            <p role="status" className="text-sm text-destructive">
              {t("balanceError")}
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={refreshBilling}
            >
              {t("retry")}
            </Button>
          </div>
        ) : (
          <p role="status" className="text-sm text-muted-foreground">
            {t("balanceLoading")}
          </p>
        )}
        <p className="text-sm text-muted-foreground">
          {t("purchaseUnavailable")}
        </p>
      </section>

      <section className="studio-surface flex flex-col gap-4 p-5 sm:p-6">
        <h2
          id="credit-history"
          className="font-heading text-lg font-semibold text-foreground"
        >
          {t("historyHeading")}
        </h2>
        {ledger?.entries.length ? (
          <Table aria-labelledby="credit-history">
            <TableHeader>
              <TableRow>
                <TableHead scope="col">{t("colActivity")}</TableHead>
                <TableHead scope="col" className="text-right">
                  {t("colAmount")}
                </TableHead>
                <TableHead scope="col" className="text-right">
                  {t("colBalance")}
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {ledger.entries.map((entry, index) => (
                <TableRow key={index}>
                  <TableCell className="wrap-anywhere whitespace-normal">
                    <div className="font-medium">
                      {t(`entryType.${entry.entry_type}`)}
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {formatReason(entry.reason)}
                    </div>
                    <time
                      dateTime={entry.created_at}
                      className="text-xs text-muted-foreground"
                    >
                      {format.dateTime(new Date(entry.created_at), {
                        dateStyle: "medium",
                        timeStyle: "short",
                      })}
                    </time>
                  </TableCell>
                  <TableCell className="font-tabular text-right">
                    {format.number(entry.amount, { signDisplay: "exceptZero" })}
                  </TableCell>
                  <TableCell className="font-tabular text-right">
                    {format.number(entry.balance_after)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : ledger ? (
          <p className="text-sm text-muted-foreground">{t("historyEmpty")}</p>
        ) : !ledgerError ? (
          <p role="status" className="text-sm text-muted-foreground">
            {t("historyLoading")}
          </p>
        ) : null}

        {ledgerError && (
          <p role="status" className="text-sm text-destructive">
            {t(ledger ? "loadMoreError" : "historyError")}
          </p>
        )}
        {(ledgerError || ledger?.next_cursor != null) && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={loadingPage}
            className="self-start rounded-full"
            onClick={handleLoadPage}
          >
            {t(
              loadingPage ? "loadingMore" : ledgerError ? "retry" : "loadMore"
            )}
          </Button>
        )}
      </section>
    </div>
  );
}
