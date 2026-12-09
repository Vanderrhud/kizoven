import { isApiRequestUrl } from "@/lib/clipper-api";
import type {
  UpscaleFormat,
  UpscalePreset,
  UpscaleScale,
} from "@/lib/upscaler-store";

export interface LoadedSourceImage {
  name: string;
  dataUrl: string;
  width: number;
  height: number;
}

export interface EnhancedImageResult {
  enhancedDataUrl: string;
  originalWidth: number;
  originalHeight: number;
  outputWidth: number;
  outputHeight: number;
  fileSizeBytes: number;
}

const MAX_OUTPUT_EDGE = 2560;

function estimateDataUrlBytes(dataUrl: string): number {
  const commaIdx = dataUrl.indexOf(",");
  if (commaIdx === -1) return 0;
  const base64Len = dataUrl.length - commaIdx - 1;
  return Math.max(0, Math.round((base64Len * 3) / 4));
}

function loadHtmlImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    if (!src.startsWith("data:")) {
      img.crossOrigin = isApiRequestUrl(src) ? "use-credentials" : "anonymous";
    }
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Could not decode image"));
    img.src = src;
  });
}

export async function readFileAsSourceImage(
  file: File
): Promise<LoadedSourceImage> {
  const dataUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Failed to read file"));
    reader.readAsDataURL(file);
  });

  const img = await loadHtmlImage(dataUrl);
  return {
    name: file.name || "uploaded-image.png",
    dataUrl,
    width: img.naturalWidth,
    height: img.naturalHeight,
  };
}

export async function loadRemoteImageAsSource(
  url: string,
  fallbackName: string
): Promise<LoadedSourceImage> {
  const img = await loadHtmlImage(url);
  const canvas = document.createElement("canvas");
  canvas.width = img.naturalWidth;
  canvas.height = img.naturalHeight;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Canvas context unavailable");
  ctx.drawImage(img, 0, 0);
  const dataUrl = canvas.toDataURL("image/png");
  return {
    name: fallbackName,
    dataUrl,
    width: img.naturalWidth,
    height: img.naturalHeight,
  };
}

/**
 * Generates an inline studio sample image locally (zero network dependency)
 * so creators can test Before/After sharpening immediately on /upscaler.
 */
export function createStudioSampleImage(
  variant: "portrait" | "scene"
): LoadedSourceImage {
  const width = 480;
  const height = 320;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return { name: `sample-${variant}.png`, dataUrl: "", width, height };
  }

  if (variant === "portrait") {
    const bg = ctx.createLinearGradient(0, 0, width, height);
    bg.addColorStop(0, "#0f172a");
    bg.addColorStop(0.55, "#1e293b");
    bg.addColorStop(1, "#1d4ed8");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, width, height);

    // Soft studio rim light behind subject
    const glow = ctx.createRadialGradient(240, 140, 16, 240, 140, 150);
    glow.addColorStop(0, "rgba(96, 165, 250, 0.55)");
    glow.addColorStop(1, "rgba(15, 23, 42, 0)");
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, width, height);

    // Stylized studio bust + crisp geometric backdrop lines
    ctx.strokeStyle = "rgba(148, 163, 184, 0.16)";
    ctx.lineWidth = 1;
    for (let x = 24; x < width; x += 24) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
      ctx.stroke();
    }

    ctx.fillStyle = "#334155";
    ctx.beginPath();
    ctx.ellipse(240, 315, 118, 92, 0, Math.PI, Math.PI * 2);
    ctx.fill();

    ctx.fillStyle = "#e2e8f0";
    ctx.beginPath();
    ctx.arc(240, 142, 54, 0, Math.PI * 2);
    ctx.fill();

    // Subtle facial highlights & studio badge typography
    ctx.fillStyle = "#0f172a";
    ctx.beginPath();
    ctx.arc(222, 136, 4.5, 0, Math.PI * 2);
    ctx.arc(258, 136, 4.5, 0, Math.PI * 2);
    ctx.fill();

    ctx.strokeStyle = "#3b82f6";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.arc(240, 142, 62, -0.5, 1.3);
    ctx.stroke();

    ctx.fillStyle = "rgba(248, 250, 252, 0.9)";
    ctx.font = "600 13px sans-serif";
    ctx.fillText("STUDIO PORTRAIT • 480×320", 24, 34);
  } else {
    const sky = ctx.createLinearGradient(0, 0, 0, height);
    sky.addColorStop(0, "#0b1120");
    sky.addColorStop(0.6, "#1e3a8a");
    sky.addColorStop(1, "#3b82f6");
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, width, height);

    // Horizon sun glow
    const sun = ctx.createRadialGradient(340, 118, 8, 340, 118, 95);
    sun.addColorStop(0, "rgba(255, 255, 255, 0.95)");
    sun.addColorStop(0.35, "rgba(147, 197, 253, 0.45)");
    sun.addColorStop(1, "rgba(59, 130, 246, 0)");
    ctx.fillStyle = sun;
    ctx.fillRect(0, 0, width, height);

    // Layered architectural skyline & ridges
    ctx.fillStyle = "#0f172a";
    ctx.beginPath();
    ctx.moveTo(0, 230);
    ctx.lineTo(110, 150);
    ctx.lineTo(220, 210);
    ctx.lineTo(350, 135);
    ctx.lineTo(480, 195);
    ctx.lineTo(480, 320);
    ctx.lineTo(0, 320);
    ctx.closePath();
    ctx.fill();

    // Fine architectural window details for sharpening test
    ctx.fillStyle = "rgba(191, 219, 254, 0.85)";
    for (let row = 0; row < 4; row += 1) {
      for (let col = 0; col < 10; col += 1) {
        ctx.fillRect(46 + col * 14, 240 + row * 14, 7, 7);
      }
    }

    ctx.fillStyle = "rgba(248, 250, 252, 0.9)";
    ctx.font = "600 13px sans-serif";
    ctx.fillText("ARCHITECTURE SCENE • 480×320", 24, 34);
  }

  // Slight deliberate softness on the low-res source so Before vs After difference is clearly inspectable
  const softCanvas = document.createElement("canvas");
  softCanvas.width = width;
  softCanvas.height = height;
  const softCtx = softCanvas.getContext("2d");
  if (softCtx) {
    softCtx.filter = "blur(0.75px)";
    softCtx.drawImage(canvas, 0, 0);
    return {
      name:
        variant === "portrait"
          ? "studio-portrait-sample.png"
          : "studio-architecture-sample.png",
      dataUrl: softCanvas.toDataURL("image/png"),
      width,
      height,
    };
  }

  return {
    name: `studio-${variant}-sample.png`,
    dataUrl: canvas.toDataURL("image/png"),
    width,
    height,
  };
}

/**
 * Local browser enhancement preview:
 * Resamples with high-quality smoothing + applies a tuned 3x3 unsharp-mask kernel
 * according to the selected detail preset. Replaced by Stage #2 cloud AI upscaling API.
 */
export async function enhanceImageLocally(
  source: LoadedSourceImage,
  scale: UpscaleScale,
  preset: UpscalePreset,
  format: UpscaleFormat
): Promise<EnhancedImageResult> {
  const img = await loadHtmlImage(source.dataUrl);
  let targetWidth = Math.round(source.width * scale);
  let targetHeight = Math.round(source.height * scale);

  // Cap max edge in local browser preview to keep tab memory safe
  const longest = Math.max(targetWidth, targetHeight);
  if (longest > MAX_OUTPUT_EDGE) {
    const ratio = MAX_OUTPUT_EDGE / longest;
    targetWidth = Math.max(1, Math.round(targetWidth * ratio));
    targetHeight = Math.max(1, Math.round(targetHeight * ratio));
  }

  const canvas = document.createElement("canvas");
  canvas.width = targetWidth;
  canvas.height = targetHeight;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) throw new Error("Canvas rendering context unavailable");

  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(img, 0, 0, targetWidth, targetHeight);

  // Preset-tuned local clarity & micro-contrast kernel
  const strength =
    preset === "crisp" ? 0.65 : preset === "portrait" ? 0.36 : 0.48;
  const contrastBoost =
    preset === "crisp" ? 1.07 : preset === "portrait" ? 1.03 : 1.05;

  const imageData = ctx.getImageData(0, 0, targetWidth, targetHeight);
  const src = imageData.data;
  const out = new Uint8ClampedArray(src.length);

  for (let y = 0; y < targetHeight; y += 1) {
    const yUp = Math.max(0, y - 1);
    const yDown = Math.min(targetHeight - 1, y + 1);
    for (let x = 0; x < targetWidth; x += 1) {
      const xLeft = Math.max(0, x - 1);
      const xRight = Math.min(targetWidth - 1, x + 1);

      const idx = (y * targetWidth + x) * 4;
      const idxUp = (yUp * targetWidth + x) * 4;
      const idxDown = (yDown * targetWidth + x) * 4;
      const idxLeft = (y * targetWidth + xLeft) * 4;
      const idxRight = (y * targetWidth + xRight) * 4;

      for (let c = 0; c < 3; c += 1) {
        const center = src[idx + c];
        const avgNeighbors =
          (src[idxUp + c] +
            src[idxDown + c] +
            src[idxLeft + c] +
            src[idxRight + c]) *
          0.25;
        const sharpened = center + (center - avgNeighbors) * strength;
        const contrasted = (sharpened - 128) * contrastBoost + 128;
        out[idx + c] = Math.min(255, Math.max(0, Math.round(contrasted)));
      }
      out[idx + 3] = src[idx + 3];
    }
  }

  imageData.data.set(out);
  ctx.putImageData(imageData, 0, 0);

  const mime =
    format === "webp"
      ? "image/webp"
      : format === "jpeg"
        ? "image/jpeg"
        : "image/png";
  const quality = format === "png" ? undefined : 0.92;
  const enhancedDataUrl = canvas.toDataURL(mime, quality);

  return {
    enhancedDataUrl,
    originalWidth: source.width,
    originalHeight: source.height,
    outputWidth: targetWidth,
    outputHeight: targetHeight,
    fileSizeBytes: estimateDataUrlBytes(enhancedDataUrl),
  };
}
