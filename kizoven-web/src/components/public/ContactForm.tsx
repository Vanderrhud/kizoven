"use client";

import * as React from "react";
import { Send } from "lucide-react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { Input } from "@/components/ui/input";
import { ShimmerButton } from "@/components/ui/shimmer-button";

export function ContactForm() {
  const t = useTranslations("contactPage");
  const [name, setName] = React.useState("");
  const [email, setEmail] = React.useState("");
  const [message, setMessage] = React.useState("");
  const [companyTrap, setCompanyTrap] = React.useState("");

  function handleSend(ev: React.FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    if (companyTrap.trim()) {
      return;
    }
    const cleanName = name.trim();
    const cleanEmail = email.trim();
    const cleanMessage = message.trim();
    const validEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail);

    if (!cleanName || !validEmail || cleanMessage.length < 5) {
      toast.error(t("invalidToast"));
      return;
    }

    toast.success(t("sentToast"));
    const subject = encodeURIComponent(`Kizoven Support — ${cleanName}`);
    const body = encodeURIComponent(
      `From: ${cleanName} (${cleanEmail})\n\n${cleanMessage}`
    );
    window.location.href = `mailto:support@kizoven.com?subject=${subject}&body=${body}`;
  }

  return (
    <form onSubmit={handleSend} noValidate className="space-y-4">
      <input
        type="text"
        name="company"
        tabIndex={-1}
        autoComplete="off"
        value={companyTrap}
        onChange={(ev) => setCompanyTrap(ev.target.value)}
        aria-hidden="true"
        className="hidden"
      />

      <div className="space-y-1.5">
        <label
          htmlFor="contact-name"
          className="block text-xs font-semibold tracking-wide text-foreground uppercase"
        >
          {t("nameLabel")}
        </label>
        <Input
          id="contact-name"
          value={name}
          onChange={(ev) => setName(ev.target.value)}
          placeholder={t("namePlaceholder")}
          className="h-10 rounded-full border-border/80 bg-background px-4 shadow-none focus-visible:border-primary"
        />
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="contact-email"
          className="block text-xs font-semibold tracking-wide text-foreground uppercase"
        >
          {t("emailLabel")}
        </label>
        <Input
          id="contact-email"
          type="email"
          value={email}
          onChange={(ev) => setEmail(ev.target.value)}
          placeholder={t("emailPlaceholder")}
          className="h-10 rounded-full border-border/80 bg-background px-4 shadow-none focus-visible:border-primary"
        />
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="contact-message"
          className="block text-xs font-semibold tracking-wide text-foreground uppercase"
        >
          {t("messageLabel")}
        </label>
        <textarea
          id="contact-message"
          rows={4}
          value={message}
          onChange={(ev) => setMessage(ev.target.value)}
          placeholder={t("messagePlaceholder")}
          className="w-full rounded-2xl border border-border/80 bg-background px-4 py-3 text-sm text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-primary"
        />
      </div>

      <ShimmerButton
        type="submit"
        background="#3B82F6"
        shimmerColor="#dbeafe"
        borderRadius="9999px"
        shimmerDuration="2.6s"
        className="h-11 gap-2 px-7 text-sm font-semibold shadow-[0_10px_28px_-8px_rgba(59,130,246,0.65)]"
      >
        <Send className="size-4" />
        <span>{t("sendAction")}</span>
      </ShimmerButton>
    </form>
  );
}
