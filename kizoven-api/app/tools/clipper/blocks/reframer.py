"""Live Block 5 (`reframer`) adapter: YuNet Mouth ROI Active Speaker (`det[10..13]`), Motion/Saliency Fallback, & Sub-Interval Tracking."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from threading import Timer
from typing import Any, Callable

import cv2
import numpy as np

from app.tools.clipper.blocks.base import BlockAdapter, BlockContext
from app.platform.config import Settings, get_settings
from app.tools.clipper.contracts.schemas import (
    ClipCropPlan,
    ClipSpan,
    ClipsPlanArtifact,
    CropPlanArtifact,
    CropRegion,
    CropShot,
    FramingMode,
    RawClipItem,
    RawClipsArtifact,
    TranscriptArtifact,
    map_global_interval_to_clip_spans,
    total_spans_duration,
)

MIN_FACE_WIDTH_RATIO = 0.05  # Ignore background faces narrower than 5% of frame width
MAX_STATIC_SHOT_SEC = 4.0  # Split long static shots > 4.0s into sub-intervals
SUB_INTERVAL_TARGET_SEC = 2.75  # ~2.5-3.0s sub-intervals for walking/moving subjects
MOUTH_ACTIVITY_LEAD_MARGIN = 0.012
MOTION_SALIENCY_DOMINANCE_RATIO = 1.6


def partition_shot_intervals(
    trim_start: float,
    trim_end: float,
    candidate_cuts: list[float],
    *,
    min_shot_sec: float = 2.0,
    max_static_shot_sec: float | None = MAX_STATIC_SHOT_SEC,
    sub_interval_sec: float = SUB_INTERVAL_TARGET_SEC,
) -> list[tuple[float, float]]:
    """Partition `[trim_start, trim_end]` enforcing minimum duration hysteresis and sub-interval splitting (`> 4.0s`)."""
    if trim_end <= trim_start:
        return [(round(trim_start, 3), round(trim_start + 0.1, 3))]

    valid_cuts = sorted(
        {
            round(t, 3)
            for t in candidate_cuts
            if trim_start < t < trim_end
        }
    )

    accepted: list[float] = [round(trim_start, 3)]
    for cut in valid_cuts:
        if (cut - accepted[-1]) >= min_shot_sec and (trim_end - cut) >= min_shot_sec:
            accepted.append(cut)
    accepted.append(round(trim_end, 3))

    base_intervals = [(accepted[i], accepted[i + 1]) for i in range(len(accepted) - 1)]
    if max_static_shot_sec is None or max_static_shot_sec <= 0:
        return base_intervals

    result: list[tuple[float, float]] = []
    for a, b in base_intervals:
        dur = b - a
        if dur > max_static_shot_sec:
            n_parts = max(2, int(round(dur / max(1.0, sub_interval_sec))))
            step = dur / float(n_parts)
            for i in range(n_parts):
                sub_a = round(a + i * step, 3)
                sub_b = round(b if i == n_parts - 1 else a + (i + 1) * step, 3)
                if sub_b > sub_a:
                    result.append((sub_a, sub_b))
        else:
            result.append((a, b))
    return result


def build_shot_from_faces(
    *,
    start: float,
    end: float,
    face_centers_x: list[float],
    source_width: int,
    source_height: int,
    active_speaker: str | None = None,
    framing_mode: FramingMode = "single_smart",
) -> CropShot:
    """Choose `fit_blur`, `single_face`, or `center_crop` 9:16 regions (1-clip-1-framing-mode; `split_screen` disabled)."""
    if framing_mode == "fit_blur":
        return CropShot(
            start=round(start, 3),
            end=round(end, 3),
            layout="fit_blur",
            active_speaker=active_speaker,
            regions=[CropRegion(x=0.0, y=0.0, width=1.0, height=1.0)],
        )

    if source_width <= source_height:
        return CropShot(
            start=round(start, 3),
            end=round(end, 3),
            layout="center_crop",
            active_speaker=active_speaker,
            regions=[CropRegion(x=0.0, y=0.0, width=1.0, height=1.0)],
        )

    w_single = round(min(1.0, (9.0 / 16.0) * (source_height / max(1, source_width))), 4)
    w_single = max(0.05, min(1.0, w_single))

    if face_centers_x:
        dom_cx = max(0.0, min(1.0, float(face_centers_x[0])))
        x = round(max(0.0, min(1.0 - w_single, dom_cx - w_single / 2.0)), 4)
        return CropShot(
            start=round(start, 3),
            end=round(end, 3),
            layout="single_face",
            active_speaker=active_speaker,
            regions=[CropRegion(x=x, y=0.0, width=w_single, height=1.0)],
        )

    center_x = round(max(0.0, (1.0 - w_single) / 2.0), 4)
    return CropShot(
        start=round(start, 3),
        end=round(end, 3),
        layout="center_crop",
        active_speaker=active_speaker,
        regions=[CropRegion(x=center_x, y=0.0, width=w_single, height=1.0)],
    )


def merge_deadzone_shots(
    shots: list[CropShot], *, deadzone: float = 0.06
) -> list[CropShot]:
    """Merge consecutive shots that share layout and stay within horizontal deadzone."""
    if not shots:
        return []

    merged: list[CropShot] = [shots[0].model_copy(deep=True)]
    for cur in shots[1:]:
        prev = merged[-1]
        same_layout = (
            prev.layout == cur.layout
            and len(prev.regions) == len(cur.regions)
        )
        within_deadzone = same_layout and all(
            abs(r1.x - r2.x) < deadzone
            for r1, r2 in zip(prev.regions, cur.regions)
        )
        if within_deadzone:
            merged[-1] = prev.model_copy(update={"end": cur.end})
        else:
            merged.append(cur.model_copy(deep=True))
    return merged


def _downscale_to_360p(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    if h <= 360 or h == 0:
        return frame
    scale = 360.0 / float(h)
    new_w = max(2, int(round(w * scale)))
    return cv2.resize(frame, (new_w, 360), interpolation=cv2.INTER_AREA)


def _scene_histogram(frame: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [32, 32], [0, 180, 0, 256])
    return cv2.normalize(hist, hist)


def _is_scene_cut(previous: np.ndarray, current: np.ndarray, threshold: float) -> bool:
    correlation = cv2.compareHist(previous, current, cv2.HISTCMP_CORREL)
    return 1.0 - max(0.0, min(1.0, correlation)) >= threshold


def _extract_clip_local_speaker_boundaries(
    transcript: TranscriptArtifact,
    spans: list[ClipSpan],
    clip_dur: float,
) -> tuple[list[float], list[tuple[float, float, str]]]:
    """Intersect speaker segments from `02_transcript.json` per span onto clip-local `0.0s..clip_dur`."""
    local_spans: list[tuple[float, float, str]] = []
    for seg in transcript.segments:
        if not seg.speaker:
            continue
        for s, e in map_global_interval_to_clip_spans(
            seg.start, seg.end, spans, clip_dur=clip_dur
        ):
            local_spans.append((s, e, seg.speaker))

    local_spans.sort(key=lambda item: (item[0], item[1]))
    cuts: list[float] = []
    prev_speaker: str | None = None
    for s, _e, spk in local_spans:
        if prev_speaker is not None and spk != prev_speaker:
            cuts.append(round(s, 3))
        prev_speaker = spk
    return cuts, local_spans


def _dominant_speaker(
    shot_start: float,
    shot_end: float,
    speaker_spans: list[tuple[float, float, str]],
) -> str | None:
    totals: dict[str, float] = {}
    for sp_start, sp_end, spk in speaker_spans:
        overlap = min(shot_end, sp_end) - max(shot_start, sp_start)
        if overlap > 0:
            totals[spk] = totals.get(spk, 0.0) + overlap
    if not totals:
        return None
    return max(totals.items(), key=lambda kv: kv[1])[0]


def _filter_valid_faces(
    detections: Any, frame_width: int, *, min_width_ratio: float = MIN_FACE_WIDTH_RATIO
) -> list[dict[str, Any]]:
    if detections is None or len(detections) == 0 or frame_width <= 0:
        return []
    valid: list[dict[str, Any]] = []
    for det in detections:
        x = float(det[0])
        y = float(det[1])
        w = float(det[2])
        h = float(det[3])
        if w <= 0 or h <= 0 or (w / float(frame_width)) < min_width_ratio:
            continue
        cx = max(0.0, min(1.0, (x + w / 2.0) / float(frame_width)))
        valid.append({"det": det, "cx": round(cx, 4), "area": w * h, "w": w, "h": h})
    return valid


def select_dominant_face_center(
    detections: Any,
    frame_width: int,
    *,
    min_width_ratio: float = MIN_FACE_WIDTH_RATIO,
) -> float | None:
    """Filter YuNet detections by minimum width ratio (`>= 5%`) and return the dominant face's X center."""
    valid = _filter_valid_faces(detections, frame_width, min_width_ratio=min_width_ratio)
    if not valid:
        return None
    valid.sort(key=lambda item: item["area"], reverse=True)
    return float(valid[0]["cx"])


def extract_mouth_roi(
    frame: np.ndarray, det: Any, *, patch_size: int = 32
) -> tuple[np.ndarray, float] | None:
    """Crop a head-translation-compensated Mouth ROI patch using YuNet landmarks (`det[8..13]`).

    Returns `(gray_patch_32x32, normalized_mouth_width)` or `None` if landmarks are missing.
    """
    if frame is None or len(det) < 14:
        return None
    fh, fw = frame.shape[:2]
    if fh <= 0 or fw <= 0:
        return None

    face_w = max(1.0, float(det[2]))
    nose_x, nose_y = float(det[8]), float(det[9])
    rm_x, rm_y = float(det[10]), float(det[11])
    lm_x, lm_y = float(det[12]), float(det[13])

    mouth_cx = (rm_x + lm_x) / 2.0
    mouth_cy = (rm_y + lm_y) / 2.0
    mouth_w = max(4.0, math.hypot(lm_x - rm_x, lm_y - rm_y))

    # Stabilize vertical anchor relative to nose->mouth span
    nose_to_mouth = max(2.0, abs(mouth_cy - nose_y))
    half_w = max(4.0, mouth_w * 0.85)
    half_h = max(4.0, max(mouth_w * 0.55, nose_to_mouth * 0.65))

    x1 = max(0, int(round(mouth_cx - half_w)))
    x2 = min(fw, int(round(mouth_cx + half_w)))
    y1 = max(0, int(round(mouth_cy - half_h)))
    y2 = min(fh, int(round(mouth_cy + half_h)))
    if x2 <= x1 + 1 or y2 <= y1 + 1:
        return None

    crop = frame[y1:y2, x1:x2]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    resized = cv2.resize(gray, (patch_size, patch_size), interpolation=cv2.INTER_AREA)
    return resized, (mouth_w / face_w)


def compute_mouth_activity_score(
    frame_t: np.ndarray,
    det_t: Any,
    frame_t100: np.ndarray,
    det_t100: Any,
) -> float:
    """Compute Mouth ROI Frame-Diff + Mouth Width Aspect Variance between `t` and `t + 100ms`."""
    roi_a = extract_mouth_roi(frame_t, det_t)
    roi_b = extract_mouth_roi(frame_t100, det_t100)
    if roi_a is None or roi_b is None:
        return 0.0
    patch_a, aspect_a = roi_a
    patch_b, aspect_b = roi_b
    frame_diff = float(np.mean(np.abs(patch_a.astype(np.float32) - patch_b.astype(np.float32)))) / 255.0
    aspect_delta = abs(aspect_b - aspect_a)
    return round(frame_diff + (aspect_delta * 2.0), 6)


def select_active_speaker_face_center(
    *,
    frame_t: np.ndarray,
    detections_t: Any,
    frame_t100: np.ndarray | None = None,
    detections_t100: Any = None,
    active_speaker: str | None = None,
    speaker_x_memory: dict[str, float] | None = None,
    min_width_ratio: float = MIN_FACE_WIDTH_RATIO,
) -> float | None:
    """Select the active speaking face center using YuNet Mouth ROI (`det[10..13]`) + speaker memory tie-breaker.

    - 0 valid faces -> returns None.
    - 1 valid face -> locks directly to that face (ignores `speaker_x_memory` on close-ups).
    - >=2 valid faces -> compares Mouth ROI speaking activity between `t` and `t + 100ms`, using
      `speaker_x_memory[active_speaker]` strictly as a tie-breaker when mouth scores are close.
    """
    frame_width = frame_t.shape[1] if frame_t is not None and frame_t.ndim >= 2 else 0
    faces_t = _filter_valid_faces(detections_t, frame_width, min_width_ratio=min_width_ratio)
    if not faces_t:
        return None
    if len(faces_t) == 1:
        return float(faces_t[0]["cx"])

    faces_t100 = (
        _filter_valid_faces(detections_t100, frame_width, min_width_ratio=min_width_ratio)
        if frame_t100 is not None
        else []
    )

    scored: list[tuple[float, float, float]] = []  # (mouth_score, area, cx)
    for f1 in faces_t:
        m_score = 0.0
        if frame_t100 is not None and faces_t100:
            # Match face across t and t + 100ms by closest horizontal center
            best_f2 = min(faces_t100, key=lambda f2: abs(f2["cx"] - f1["cx"]))
            if abs(best_f2["cx"] - f1["cx"]) < 0.18:
                m_score = compute_mouth_activity_score(
                    frame_t, f1["det"], frame_t100, best_f2["det"]
                )
        scored.append((m_score, float(f1["area"]), float(f1["cx"])))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    top_score, _, top_cx = scored[0]
    second_score = scored[1][0]

    # Clear active speaker via Mouth ROI activity
    if top_score > 0.01 and (top_score - second_score) >= MOUTH_ACTIVITY_LEAD_MARGIN:
        if speaker_x_memory is not None and active_speaker:
            speaker_x_memory[active_speaker] = top_cx
        return top_cx

    # Tie-breaker: use remembered horizontal position for Deepgram `active_speaker` on multi-face shots
    if speaker_x_memory is not None and active_speaker and active_speaker in speaker_x_memory:
        mem_x = speaker_x_memory[active_speaker]
        closest = min(faces_t, key=lambda f: abs(f["cx"] - mem_x))
        return float(closest["cx"])

    # Fallback: largest valid face area
    faces_t.sort(key=lambda f: f["area"], reverse=True)
    return float(faces_t[0]["cx"])


def detect_motion_saliency_center(
    frame_t: np.ndarray,
    frame_t100: np.ndarray | None = None,
    *,
    dominance_ratio: float = MOTION_SALIENCY_DOMINANCE_RATIO,
) -> float | None:
    """Fallback Brain (zero faces): compute horizontal 360p Motion Energy + Sobel Saliency focal center."""
    if frame_t is None or frame_t.size == 0:
        return None
    small_a = _downscale_to_360p(frame_t)
    gray_a = (
        cv2.cvtColor(small_a, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if small_a.ndim == 3
        else small_a.astype(np.float32)
    )
    h, w = gray_a.shape[:2]
    if w < 16 or h < 16:
        return None

    # Sobel edge saliency profile along X axis
    gx = cv2.Sobel(gray_a, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray_a, cv2.CV_32F, 0, 1, ksize=3)
    edge_profile = np.mean(np.abs(gx) + np.abs(gy), axis=0)
    edge_max = float(np.max(edge_profile))
    edge_norm = edge_profile / edge_max if edge_max > 1e-6 else np.zeros_like(edge_profile)

    # Frame-difference motion energy along X axis
    if frame_t100 is not None and frame_t100.size > 0:
        small_b = _downscale_to_360p(frame_t100)
        if small_b.shape[:2] != (h, w):
            small_b = cv2.resize(small_b, (w, h), interpolation=cv2.INTER_AREA)
        gray_b = (
            cv2.cvtColor(small_b, cv2.COLOR_BGR2GRAY).astype(np.float32)
            if small_b.ndim == 3
            else small_b.astype(np.float32)
        )
        motion_profile = np.mean(np.abs(gray_b - gray_a), axis=0)
        mot_max = float(np.max(motion_profile))
        mot_norm = motion_profile / mot_max if mot_max > 1e-6 else np.zeros_like(motion_profile)
        combined = 0.65 * mot_norm + 0.35 * edge_norm
    else:
        combined = edge_norm

    win = max(5, int(round(w * 0.15)))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    smoothed = np.convolve(combined, kernel, mode="same")

    mean_energy = float(np.mean(smoothed))
    peak_idx = int(np.argmax(smoothed))
    peak_energy = float(smoothed[peak_idx])
    if peak_energy <= 0.05 or mean_energy <= 1e-6:
        return None
    if (peak_energy / mean_energy) < dominance_ratio:
        return None
    return round(max(0.0, min(1.0, peak_idx / float(w))), 4)


class LiveReframerAdapter(BlockAdapter):
    """Live Block 5 adapter: YuNet Mouth ROI Active Speaker, Motion/Saliency Fallback, & Sub-Interval Tracking."""

    block_name = "reframer"
    adapter_name = "scene_face_reframer"
    description = (
        "Live 9:16 reframer: YuNet Mouth ROI (det[10..13]) active speaker detection + Deepgram speaker tie-breaker, "
        "Motion/Saliency fallback tracker, >4s sub-interval tracking, and 1-clip-1-framing-mode enforcement"
    )
    mode = "live"
    required_artifacts = ("02_transcript.json", "04_clips_raw.json")
    output_artifact = "04_crop_plan.json"

    def __init__(
        self,
        *,
        settings_provider: Callable[[], Settings] = get_settings,
        yunet_model_path: Path | None = None,
        ffmpeg_bin: str = "ffmpeg",
        ffprobe_bin: str = "ffprobe",
    ) -> None:
        self.settings_provider = settings_provider
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin
        default_model = Path(__file__).resolve().parents[3] / "models" / "face_detection_yunet_2023mar.onnx"
        e2b_model = Path("/opt/autoclipper/models/face_detection_yunet_2023mar.onnx")
        if yunet_model_path is not None:
            self.yunet_model_path = yunet_model_path
        elif default_model.is_file():
            self.yunet_model_path = default_model
        else:
            self.yunet_model_path = e2b_model

        self._yunet: Any | None = None
        self._yunet_loaded: bool = False

    def _get_yunet(self) -> Any | None:
        if not self._yunet_loaded:
            self._yunet_loaded = True
            if self.yunet_model_path.is_file() and hasattr(cv2, "FaceDetectorYN"):
                self._yunet = cv2.FaceDetectorYN.create(
                    str(self.yunet_model_path),
                    "",
                    (320, 320),
                    score_threshold=0.65,
                    nms_threshold=0.3,
                    top_k=10,
                )
        return self._yunet

    def run(self, ctx: BlockContext) -> CropPlanArtifact:
        cfg = self.settings_provider()
        transcript = ctx.workspace.read_json_artifact(
            "02_transcript.json", TranscriptArtifact
        )
        raw_clips = ctx.workspace.read_json_artifact(
            "04_clips_raw.json", RawClipsArtifact
        )
        suggested_by_clip: dict[str, FramingMode | None] = {}
        if ctx.workspace.has_artifact("03_clips_plan.json"):
            try:
                cplan = ctx.workspace.read_json_artifact("03_clips_plan.json", ClipsPlanArtifact)
                suggested_by_clip = {c.clip_id: c.suggested_framing for c in cplan.clips}
            except Exception:
                suggested_by_clip = {}

        job_framing: FramingMode = ctx.job_config.framing_mode

        target_raw_clips = (
            [item for item in raw_clips.clips if item.clip_id == ctx.target_clip_id]
            if ctx.target_clip_id
            else list(raw_clips.clips)
        )
        if ctx.target_clip_id and not target_raw_clips:
            raise RuntimeError(
                f"Target clip_id '{ctx.target_clip_id}' not found in 04_clips_raw.json"
            )

        plans: list[ClipCropPlan] = []
        for item in target_raw_clips:
            video_path = ctx.workspace.resolve_artifact_path(item.raw_path)
            if (
                ctx.target_clip_id == item.clip_id
                and ctx.clip_overrides is not None
                and ctx.clip_overrides.framing_mode is not None
            ):
                eff_framing: FramingMode = ctx.clip_overrides.framing_mode
            else:
                # 1 Clip = 1 Framing Mode: honor clip.suggested_framing == "fit_blur" when job allows
                eff_framing = (
                    "fit_blur"
                    if (job_framing == "fit_blur" or suggested_by_clip.get(item.clip_id) == "fit_blur")
                    else "single_smart"
                )
            plans.append(
                self._plan_single_clip(
                    item, video_path, transcript, cfg, framing_mode=eff_framing
                )
            )

        if ctx.target_clip_id and ctx.workspace.has_artifact(self.output_artifact):
            existing = ctx.workspace.read_json_artifact(self.output_artifact, CropPlanArtifact)
            updated_by_id = {p.clip_id: p for p in plans}
            merged_plans = [updated_by_id.get(p.clip_id, p) for p in existing.plans]
            seen_ids = {p.clip_id for p in merged_plans}
            for p in plans:
                if p.clip_id not in seen_ids:
                    merged_plans.append(p)
            artifact = CropPlanArtifact(
                reframer_adapter=self.adapter_name,
                plans=merged_plans,
            )
        else:
            artifact = CropPlanArtifact(
                reframer_adapter=self.adapter_name,
                plans=plans,
            )
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact

    def _plan_single_clip(
        self,
        item: RawClipItem,
        video_path: Path,
        transcript: TranscriptArtifact,
        cfg: Settings,
        *,
        framing_mode: FramingMode = "single_smart",
    ) -> ClipCropPlan:
        dimensions = self._probe_dimensions(video_path)
        cap = None
        try:
            if dimensions is None:
                cap = cv2.VideoCapture(str(video_path))
                if not cap.isOpened():
                    raise RuntimeError(f"Could not open raw clip video: {video_path}")
                dimensions = (
                    int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1920,
                    int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 1080,
                )
            src_w, src_h = dimensions
            spans = item.spans or [
                ClipSpan(
                    start=item.trim_start_sec,
                    end=item.trim_end_sec,
                    segment_ids=["S001"],
                )
            ]
            clip_dur = max(0.5, total_spans_duration(spans))

            if framing_mode == "fit_blur":
                return ClipCropPlan(
                    clip_id=item.clip_id,
                    source_width=src_w,
                    source_height=src_h,
                    shots=[
                        build_shot_from_faces(
                            start=0.0,
                            end=clip_dur,
                            face_centers_x=[],
                            source_width=src_w,
                            source_height=src_h,
                            framing_mode="fit_blur",
                        )
                    ],
                )

            if src_w <= src_h:
                return ClipCropPlan(
                    clip_id=item.clip_id,
                    source_width=src_w,
                    source_height=src_h,
                    shots=[
                        build_shot_from_faces(
                            start=0.0,
                            end=clip_dur,
                            face_centers_x=[],
                            source_width=src_w,
                            source_height=src_h,
                            framing_mode="single_smart",
                        )
                    ],
                )

            ss_offset = max(0.0, item.trim_start_sec - item.buffer_start_sec)
            proxy = self._decode_sequential_proxy(
                video_path,
                src_w=src_w,
                src_h=src_h,
                ss_offset=ss_offset,
                clip_dur=clip_dur,
                threshold=cfg.reframer_scene_threshold,
            )
            if proxy is None:
                if cap is None:
                    cap = cv2.VideoCapture(str(video_path))
                    if not cap.isOpened():
                        raise RuntimeError(f"Could not open raw clip video: {video_path}")
                scene_cuts = self._detect_scene_cuts(
                    cap, ss_offset=ss_offset, clip_dur=clip_dur,
                    threshold=cfg.reframer_scene_threshold,
                )
            else:
                scene_cuts, frames = proxy
            speaker_cuts, speaker_spans = _extract_clip_local_speaker_boundaries(
                transcript, spans, clip_dur
            )

            intervals = partition_shot_intervals(
                0.0,
                clip_dur,
                [*scene_cuts, *speaker_cuts],
                min_shot_sec=cfg.reframer_min_shot_sec,
                max_static_shot_sec=MAX_STATIC_SHOT_SEC,
            )

            speaker_x_memory: dict[str, float] = {}
            raw_shots: list[CropShot] = []
            for s_start, s_end in intervals:
                active_spk = _dominant_speaker(s_start, s_end, speaker_spans)
                sample_options = dict(
                    shot_start=s_start,
                    shot_end=s_end,
                    active_speaker=active_spk,
                    speaker_x_memory=speaker_x_memory,
                )
                if proxy is None:
                    focal_xs = self._sample_shot_focal_center(cap, ss_offset=ss_offset, **sample_options)
                else:
                    focal_xs = self._sample_shot_focal_center_from_proxy(frames, **sample_options)
                raw_shots.append(
                    build_shot_from_faces(
                        start=s_start,
                        end=s_end,
                        face_centers_x=focal_xs,
                        source_width=src_w,
                        source_height=src_h,
                        active_speaker=active_spk,
                        framing_mode="single_smart",
                    )
                )

            stabilized = merge_deadzone_shots(
                raw_shots, deadzone=cfg.reframer_deadzone
            )
            return ClipCropPlan(
                clip_id=item.clip_id,
                source_width=src_w,
                source_height=src_h,
                shots=stabilized,
            )
        finally:
            if cap is not None:
                cap.release()

    def _probe_dimensions(self, video_path: Path) -> tuple[int, int] | None:
        try:
            result = subprocess.run(
                [
                    self.ffprobe_bin, "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height", "-of", "csv=p=0",
                    str(video_path),
                ],
                capture_output=True, text=True, check=True, timeout=10,
            )
            width, height = map(int, result.stdout.strip().split(","))
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
        return (width, height) if width > 0 and height > 0 else None

    def _decode_sequential_proxy(
        self,
        video_path: Path,
        *,
        src_w: int,
        src_h: int,
        ss_offset: float,
        clip_dur: float,
        threshold: float,
    ) -> tuple[list[float], dict[int, bytes]] | None:
        """Decode once at 10 fps and keep only the 2 fps anchors and their companions."""
        proxy_h = min(360, max(2, src_h // 2 * 2))
        proxy_w = max(2, round(src_w * proxy_h / src_h) // 2 * 2)
        frame_size = proxy_w * proxy_h * 3
        cmd = [
            self.ffmpeg_bin, "-v", "error", "-ss", f"{ss_offset:.3f}", "-t", f"{clip_dur:.3f}",
            "-i", str(video_path), "-an", "-sn", "-dn",
            "-vf", f"fps=10,scale={proxy_w}:{proxy_h}:flags=area",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
        ]
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
        except OSError:
            return None

        assert proc.stdout is not None
        # Kill a hung decoder to unblock the pipe read and let OpenCV take over.
        timer = Timer(max(30.0, 2 * clip_dur), proc.kill)
        try:
            timer.start()
            cuts: list[float] = []
            frames: dict[int, bytes] = {}
            previous = None
            idx = 0
            while data := proc.stdout.read(frame_size):
                if len(data) != frame_size:
                    return None
                if idx % 5 in (0, 1):
                    frame = np.frombuffer(data, dtype=np.uint8).reshape(proxy_h, proxy_w, 3)
                    if idx % 5 == 0:
                        hist = _scene_histogram(frame)
                        if previous is not None and _is_scene_cut(previous, hist, threshold):
                            cuts.append(idx / 10)
                        previous = hist
                    ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                    if ok:
                        frames[idx] = jpeg.tobytes()
                    del frame
                idx += 1
            if proc.wait(timeout=5) == 0 and frames:
                return cuts, frames
            return None
        except (OSError, subprocess.TimeoutExpired, cv2.error):
            return None
        finally:
            timer.cancel()
            if timer.ident is not None:
                timer.join()
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()
            proc.wait()

    def _detect_scene_cuts(
        self,
        cap: cv2.VideoCapture,
        *,
        ss_offset: float,
        clip_dur: float,
        threshold: float,
    ) -> list[float]:
        """Detect visual scene cuts at ~2 fps on 360p HSV histograms (clip-local timestamps)."""
        cuts: list[float] = []
        prev_hist = None
        t_local = 0.0
        step_sec = 0.5

        while t_local < clip_dur:
            cap.set(cv2.CAP_PROP_POS_MSEC, (ss_offset + t_local) * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            hist = _scene_histogram(_downscale_to_360p(frame))
            if prev_hist is not None and _is_scene_cut(prev_hist, hist, threshold):
                cuts.append(round(t_local, 3))
            prev_hist = hist
            t_local += step_sec
        return cuts

    def _detect_faces_360p(self, small_frame: np.ndarray) -> Any:
        yunet = self._get_yunet()
        if yunet is None:
            return None
        h, w = small_frame.shape[:2]
        if w <= 0 or h <= 0:
            return None
        yunet.setInputSize((w, h))
        _ret, detections = yunet.detect(small_frame)
        return detections

    def _sample_shot_focal_center(
        self,
        cap: cv2.VideoCapture,
        *,
        ss_offset: float,
        shot_start: float,
        shot_end: float,
        active_speaker: str | None,
        speaker_x_memory: dict[str, float],
    ) -> list[float]:
        """Sample adjacent `(t, t + 100ms)` 360p frame pairs for YuNet Mouth ROI or Motion/Saliency fallback."""
        def read_pair(t_loc: float) -> tuple[np.ndarray | None, np.ndarray | None]:
            cap.set(cv2.CAP_PROP_POS_MSEC, (ss_offset + t_loc) * 1000.0)
            ok1, frame1 = cap.read()
            if not ok1 or frame1 is None:
                return None, None
            cap.set(cv2.CAP_PROP_POS_MSEC, (ss_offset + t_loc + 0.1) * 1000.0)
            ok2, frame2 = cap.read()
            small2 = _downscale_to_360p(frame2) if ok2 and frame2 is not None else None
            return _downscale_to_360p(frame1), small2

        return self._sample_focal_centers(
            read_pair, shot_start, shot_end, active_speaker, speaker_x_memory
        )

    def _sample_shot_focal_center_from_proxy(
        self,
        frames: dict[int, bytes],
        *,
        shot_start: float,
        shot_end: float,
        active_speaker: str | None,
        speaker_x_memory: dict[str, float],
    ) -> list[float]:
        anchors = [
            k for k in range(math.ceil(shot_start * 2) * 5, math.floor(shot_end * 2) * 5 + 1, 5)
            if k in frames and k + 1 in frames
        ]
        if not anchors:
            return []

        def read_pair(t_loc: float) -> tuple[np.ndarray | None, np.ndarray | None]:
            target = round(t_loc * 2) * 5
            k = min(anchors, key=lambda anchor: abs(anchor - target))
            first = cv2.imdecode(np.frombuffer(frames[k], dtype=np.uint8), cv2.IMREAD_COLOR)
            second = cv2.imdecode(np.frombuffer(frames[k + 1], dtype=np.uint8), cv2.IMREAD_COLOR)
            return first, second

        return self._sample_focal_centers(
            read_pair, shot_start, shot_end, active_speaker, speaker_x_memory
        )

    def _sample_focal_centers(
        self,
        read_pair: Callable[[float], tuple[np.ndarray | None, np.ndarray | None]],
        shot_start: float,
        shot_end: float,
        active_speaker: str | None,
        speaker_x_memory: dict[str, float],
    ) -> list[float]:
        dur = max(0.1, shot_end - shot_start)
        sample_points = [shot_start + dur * frac for frac in (0.25, 0.5, 0.75)]
        face_centers: list[float] = []
        motion_centers: list[float] = []

        for t_loc in sample_points:
            small1, small2 = read_pair(t_loc)
            if small1 is None:
                continue

            det1 = self._detect_faces_360p(small1)
            det2 = self._detect_faces_360p(small2) if small2 is not None else None

            cx = select_active_speaker_face_center(
                frame_t=small1,
                detections_t=det1,
                frame_t100=small2,
                detections_t100=det2,
                active_speaker=active_speaker,
                speaker_x_memory=speaker_x_memory,
            )
            if cx is not None:
                face_centers.append(cx)
            else:
                # Fallback Brain: Motion Energy + Sobel Saliency focal center
                m_cx = detect_motion_saliency_center(small1, small2)
                if m_cx is not None:
                    motion_centers.append(m_cx)

        # Primary Brain majority vote (>= 2 of 3 samples)
        if len(face_centers) >= 2:
            face_centers.sort()
            return [round(face_centers[len(face_centers) // 2], 4)]

        # Fallback Brain dominance & stability guard (>= 2 consistent samples within 0.15 spread)
        if len(motion_centers) >= 2:
            motion_centers.sort()
            if (motion_centers[-1] - motion_centers[0]) <= 0.15:
                return [round(motion_centers[len(motion_centers) // 2], 4)]

        return []
