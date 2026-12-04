import type { MetadataRoute } from "next";
import { getWebUrl } from "@/lib/env";

const PUBLIC_PATHS = [
  "",
  "/tools",
  "/tools/video-clipper",
  "/tools/image-upscaler",
  "/pricing",
  "/contact",
  "/legal/terms",
  "/legal/privacy",
  "/legal/refund",
];

export default function sitemap(): MetadataRoute.Sitemap {
  const baseUrl = getWebUrl().replace(/\/+$/, "");
  const lastModified = new Date();

  return PUBLIC_PATHS.map((path) => ({
    url: `${baseUrl}${path || "/"}`,
    lastModified,
    changeFrequency: path.startsWith("/legal") ? "monthly" : "weekly",
    priority: path === "" ? 1 : path.startsWith("/tools") ? 0.9 : 0.7,
  }));
}
