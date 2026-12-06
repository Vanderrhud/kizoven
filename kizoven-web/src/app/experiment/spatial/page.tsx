import type { Metadata } from "next";
import { Space_Grotesk } from "next/font/google";
import { getAppUrl } from "@/lib/env";
import SpatialExperience from "./spatial-experience";

const space = Space_Grotesk({ subsets: ["latin"] });

export const metadata: Metadata = {
  title: "Spatial experiment",
  robots: { index: false, follow: false },
};

export default function SpatialExperimentPage() {
  return (
    <div className={space.className}>
      <SpatialExperience appUrl={getAppUrl()} />
    </div>
  );
}
