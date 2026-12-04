import type { MetadataRoute } from "next";
import { getWebUrl } from "@/lib/env";

export default function robots(): MetadataRoute.Robots {
  const baseUrl = getWebUrl().replace(/\/+$/, "");

  return {
    rules: [
      {
        userAgent: "*",
        allow: "/",
      },
    ],
    sitemap: `${baseUrl}/sitemap.xml`,
  };
}
