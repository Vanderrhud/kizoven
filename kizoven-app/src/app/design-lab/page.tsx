import type { Metadata } from "next";
import { DesignLabClient } from "@/components/design-lab/DesignLabClient";

export const metadata: Metadata = {
  title: "Design Lab (KZ-02)",
  robots: {
    index: false,
    follow: false,
  },
};

export default function DesignLabPage() {
  return <DesignLabClient />;
}
