"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import {
  CreditCard,
  FolderOpen,
  Home,
  Scissors,
  Sparkles,
  UserCog,
} from "lucide-react";
import { useTranslations } from "next-intl";
import { useHotkeys } from "react-hotkeys-hook";
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
} from "@/components/ui/command";

interface CommandMenuProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function CommandMenu({ open, onOpenChange }: CommandMenuProps) {
  const router = useRouter();
  const tNav = useTranslations("nav");
  const tCommand = useTranslations("command");
  const tAvatar = useTranslations("avatar");

  useHotkeys(
    "mod+k",
    (event) => {
      event.preventDefault();
      onOpenChange(!open);
    },
    { enableOnFormTags: true },
    [open, onOpenChange]
  );

  function goTo(href: string) {
    onOpenChange(false);
    router.push(href);
  }

  return (
    <CommandDialog
      open={open}
      onOpenChange={onOpenChange}
      title={tCommand("title")}
      description={tCommand("description")}
    >
      <Command>
        <CommandInput placeholder={tCommand("placeholder")} />
        <CommandList className="p-1.5">
          <CommandEmpty>{tCommand("empty")}</CommandEmpty>

          <CommandGroup heading={tCommand("navigationGroup")}>
            <CommandItem onSelect={() => goTo("/")}>
              <Home className="size-4 text-primary" />
              <span>{tNav("home")}</span>
            </CommandItem>
            <CommandItem onSelect={() => goTo("/clipper")}>
              <Scissors className="size-4 text-primary" />
              <span>{tNav("videoClipper")}</span>
            </CommandItem>
            <CommandItem onSelect={() => goTo("/upscaler")}>
              <Sparkles className="size-4 text-primary" />
              <span>{tNav("imageUpscaler")}</span>
            </CommandItem>
            <CommandItem onSelect={() => goTo("/assets")}>
              <FolderOpen className="size-4 text-primary" />
              <span>{tNav("assets")}</span>
            </CommandItem>
          </CommandGroup>

          <CommandSeparator />

          <CommandGroup heading={tCommand("accountGroup")}>
            <CommandItem onSelect={() => goTo("/billing")}>
              <CreditCard className="size-4 text-muted-foreground" />
              <span>{tCommand("billing")}</span>
            </CommandItem>
            <CommandItem onSelect={() => goTo("/account")}>
              <UserCog className="size-4 text-muted-foreground" />
              <span>{tAvatar("account")}</span>
            </CommandItem>
          </CommandGroup>
        </CommandList>
      </Command>
    </CommandDialog>
  );
}
