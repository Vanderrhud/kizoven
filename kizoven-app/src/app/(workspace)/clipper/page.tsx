import type { Metadata } from "next";
import { AutoClipperPilot } from "@/components/clipper/AutoClipperPilot";

export const metadata: Metadata = {
  title: "Auto Clipper",
};

export default function ClipperPage() {
  return <AutoClipperPilot />;
}
