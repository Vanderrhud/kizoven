"""Typed Pydantic v2 JSON contracts for all six Auto-Clipper Lego blocks."""

from typing import Annotated, Literal
from pydantic import AfterValidator, AliasChoices, BaseModel, Field, StringConstraints, model_validator

BLOCK_ORDER: tuple[str, ...] = (
    "ingestor",
    "transcriber",
    "curator",
    "clip_fetcher",
    "reframer",
    "renderer",
)

SourceType = Literal["youtube_url", "external_url", "uploaded_media"]
IngestMode = Literal["transcript_first", "audio_first"]
TranscriptStage = Literal["coarse_caption", "word_precise"]
CropLayout = Literal["single_face", "split_screen", "center_crop", "fit_blur"]
BlockRunStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
JobStatus = Literal[
    "created",
    "queued",
    "running",
    "in_progress",
    "awaiting_selection",
    "completed",
    "failed",
    "cancelled",
]
AdapterMode = Literal["stub", "live"]

ProcessMode = Literal["auto", "review"]
AnglePreset = Literal["auto_viral", "controversy", "education", "comedy"]
FramingMode = Literal["single_smart", "fit_blur"]
SubtitlePreset = Literal["viral_pop", "clean_karaoke", "boxed_highlight", "none"]
OutputResolution = Literal["720p", "1080p"]

UploadBackend = Literal["local", "r2"]
UploadStatus = Literal["uploading", "sealed", "aborted"]
UploadSHA256 = Annotated[
    str, StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$"),
    AfterValidator(str.lower),
]
UploadETag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
DEFAULT_UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024
MAX_UPLOAD_PARTS = 10_000
TIMELINE_TICKS_PER_SEC = 90_000


def seconds_to_ticks(sec: float) -> int:
    return int(round(float(sec) * TIMELINE_TICKS_PER_SEC))


def ticks_to_seconds(ticks: int) -> float:
    return ticks / TIMELINE_TICKS_PER_SEC


def ticks_to_ass_centiseconds(ticks: int) -> int:
    return (max(0, int(ticks)) + 450) // 900


class CreateUploadSessionRequest(BaseModel):
    filename: str
    total_size_bytes: int = Field(ge=1)
    chunk_size_bytes: int = Field(default=DEFAULT_UPLOAD_CHUNK_SIZE, ge=1)
    expected_sha256: UploadSHA256 | None = Field(
        default=None, validation_alias=AliasChoices("expected_sha256", "sha256")
    )


class AcknowledgeUploadPartRequest(BaseModel):
    etag: UploadETag
    size_bytes: int


class CompleteUploadPart(BaseModel):
    part_number: int = Field(validation_alias=AliasChoices("part_number", "PartNumber"))
    etag: UploadETag = Field(validation_alias=AliasChoices("etag", "ETag"))
    size_bytes: int | None = None


class CompleteUploadSessionRequest(BaseModel):
    parts: list[CompleteUploadPart] | None = None
    sha256: UploadSHA256 | None = None


class UploadPartReceipt(BaseModel):
    size_bytes: int
    etag: str
    sha256: str | None = None


class UploadSessionReceipt(BaseModel):
    upload_id: str
    job_id: str
    filename: str
    backend: UploadBackend
    target_source_uri: str
    expected_size_bytes: int
    expected_sha256: str | None
    chunk_size_bytes: int
    total_parts: int
    uploaded_parts: dict[str, UploadPartReceipt]
    missing_parts: list[int]
    status: UploadStatus
    verified_size_bytes: int | None
    verified_sha256: str | None
    sealed_at: str | None
    created_at: str
    updated_at: str


class UploadPartGrant(BaseModel):
    backend: UploadBackend
    part_number: int
    size_bytes: int
    upload_url: str
    expires_sec: int


class JobConfig(BaseModel):
    """Extensible per-job configuration persisted as JSONB in `jobs.job_config`."""

    process_mode: ProcessMode = "auto"
    min_clips: int = Field(default=1, ge=1, le=100)
    max_clips: int = Field(default=5, ge=1, le=100)
    min_clip_sec: float = Field(default=30.0, ge=5.0, le=300.0)
    max_clip_sec: float = Field(default=75.0, ge=10.0, le=600.0)
    angle_preset: AnglePreset = "auto_viral"
    custom_brief: str = ""
    keyterms: list[str] = Field(default_factory=list)
    framing_mode: FramingMode = "single_smart"
    subtitle_preset: SubtitlePreset = "viral_pop"
    output_resolution: OutputResolution = "720p"
    selected_clip_ids: list[str] | None = None
    explicit_clip_range: bool = False

    @model_validator(mode="after")
    def validate_bounds(self) -> "JobConfig":
        if self.max_clip_sec <= self.min_clip_sec:
            raise ValueError("max_clip_sec must be strictly greater than min_clip_sec")
        if self.max_clips < self.min_clips:
            raise ValueError("max_clips must be greater than or equal to min_clips")
        if "explicit_clip_range" not in self.model_fields_set and (
            "min_clips" in self.model_fields_set or "max_clips" in self.model_fields_set
        ):
            self.explicit_clip_range = True
        return self


class WordEdit(BaseModel):
    """Non-destructive word edit anchored by global `02_transcript.json` millisecond timestamps."""

    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str = Field(min_length=0)

    @model_validator(mode="after")
    def validate_bounds(self) -> "WordEdit":
        if self.end_ms <= self.start_ms:
            raise ValueError("WordEdit end_ms must be strictly greater than start_ms")
        return self


class SubtitleStyleOverrides(BaseModel):
    vertical_position_pct: float | None = Field(default=None, ge=5.0, le=90.0)
    text_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    highlight_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    font_size_scale: float | None = Field(default=None, ge=0.6, le=1.6)
    uppercase: bool | None = None
    words_per_caption: int | None = Field(default=None, ge=1, le=8)


class ClipOverrides(BaseModel):
    """Per-clip non-destructive polish overrides applied during selective re-render."""

    subtitle_preset: SubtitlePreset | None = None
    subtitle_style: SubtitleStyleOverrides | None = None
    framing_mode: FramingMode | None = None
    output_resolution: OutputResolution | None = None
    trim_start_sec: float | None = Field(default=None, ge=0.0)
    trim_end_sec: float | None = Field(default=None, gt=0.0)
    word_edits: list[WordEdit] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_trim_pair(self) -> "ClipOverrides":
        if (
            self.trim_start_sec is not None
            and self.trim_end_sec is not None
            and self.trim_end_sec <= self.trim_start_sec
        ):
            raise ValueError("trim_end_sec must be strictly greater than trim_start_sec")
        return self


class ClipOverridesPatch(ClipOverrides):
    """PATCH payload for per-clip overrides with optional optimistic concurrency guard."""

    expected_head_revision_id: str | None = None


class HeatmapPeak(BaseModel):
    """Audience retention / Most Replayed hotspot extracted from source metadata."""

    start_time: float = Field(ge=0.0)
    end_time: float = Field(gt=0.0)
    value: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_bounds(self) -> "HeatmapPeak":
        if self.end_time <= self.start_time:
            raise ValueError("HeatmapPeak end_time must be strictly greater than start_time")
        return self


class VideoChapter(BaseModel):
    """Topic chapter marker extracted from source metadata."""

    start_time: float = Field(ge=0.0)
    end_time: float = Field(gt=0.0)
    title: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_bounds(self) -> "VideoChapter":
        if self.end_time <= self.start_time:
            raise ValueError("VideoChapter end_time must be strictly greater than start_time")
        return self


class MetaArtifact(BaseModel):
    """Block 1 (`ingestor`) output stored at `01_meta.json`."""

    job_id: str = Field(min_length=1)
    source_type: SourceType
    source_uri: str = Field(min_length=1)
    title: str = Field(min_length=1)
    duration_sec: float = Field(ge=0.0)
    ingest_mode: IngestMode
    caption_path: str | None = None
    audio_path: str | None = None
    detected_language: str | None = None
    selected_audio_format: str | None = None
    selected_audio_language: str | None = None
    thumbnail_url: str | None = None
    channel: str | None = None
    source_width: int | None = None
    source_height: int | None = None
    description_summary: str | None = None
    chapters: list[VideoChapter] = Field(default_factory=list)
    heatmap_peaks: list[HeatmapPeak] = Field(default_factory=list)


class CaptionCue(BaseModel):
    """Single normalized subtitle cue extracted from source captions."""

    id: str = Field(min_length=1)
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_bounds(self) -> "CaptionCue":
        if self.end <= self.start:
            raise ValueError("Caption cue end timestamp must be strictly greater than start")
        return self


class CoarseCaptionArtifact(BaseModel):
    """Optional Block 1 (`ingestor`) caption output stored at `01_captions.json` for Block 3 context."""

    source: str = Field(default="youtube_caption", min_length=1)
    language: str = Field(min_length=1)
    is_auto_generated: bool = False
    segments: list[CaptionCue] = Field(min_length=1)


class WordTimestamp(BaseModel):
    """Single word timing with optional speaker diarization label."""

    word: str = Field(min_length=1)
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    speaker: str | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> "WordTimestamp":
        if self.end < self.start:
            raise ValueError("Word end timestamp must be >= start timestamp")
        return self


class TranscriptSegment(BaseModel):
    """Sentence/utterance segment with stable ID for compact LLM curation."""

    id: str = Field(min_length=1)
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    text: str = Field(min_length=1)
    speaker: str | None = None
    words: list[WordTimestamp] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_bounds(self) -> "TranscriptSegment":
        if self.end < self.start:
            raise ValueError("Segment end timestamp must be >= start timestamp")
        return self


class TranscriptArtifact(BaseModel):
    """Block 2 (`transcriber`) output stored at `02_transcript.json`."""

    provider: str = Field(min_length=1)
    language: str = Field(min_length=1)
    stage: TranscriptStage
    segments: list[TranscriptSegment] = Field(min_length=1)


class ClipSpan(BaseModel):
    """Ordered contiguous time span (`start..end` and `segment_ids`) supporting straight and jump-cut clips."""

    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    segment_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_bounds(self) -> "ClipSpan":
        if self.end <= self.start:
            raise ValueError("ClipSpan end timestamp must be strictly greater than start")
        return self


def map_global_to_clip_time(
    t_global: float, spans: list[ClipSpan]
) -> float | None:
    """Map global source timestamp `t_global` onto clip-local `0.0s..clip_dur`.

    Returns `None` when `t_global` falls outside all spans (including skipped jump-cut gaps).
    """
    target = seconds_to_ticks(t_global)
    offset = 0
    for sp in spans:
        start, end = seconds_to_ticks(sp.start), seconds_to_ticks(sp.end)
        if start <= target <= end:
            return ticks_to_seconds(offset + target - start)
        offset += max(0, end - start)
    return None


def map_global_interval_to_clip_spans(
    start_global: float,
    end_global: float,
    spans: list[ClipSpan],
    *,
    clip_dur: float | None = None,
    allow_point: bool = False,
    coalesce_contiguous: bool = False,
) -> list[tuple[float, float]]:
    """Intersect global `[start_global, end_global]` against each `ClipSpan` in order.

    Returns clip-local `(local_start, local_end)` segments clamped strictly to each span's
    clip-local window (and `clip_dur` when provided) without bleeding across jump-cut gaps
    or clamping unmapped endpoints to `0.0` / `clip_dur`.
    """
    if end_global < start_global:
        return []
    start_global_ticks = seconds_to_ticks(start_global)
    end_global_ticks = seconds_to_ticks(end_global)
    span_ticks = [(seconds_to_ticks(sp.start), seconds_to_ticks(sp.end)) for sp in spans]
    max_dur = (
        sum(max(0, end - start) for start, end in span_ticks)
        if clip_dur is None
        else max(0, seconds_to_ticks(clip_dur))
    )
    pieces: list[tuple[int, int, int]] = []
    offset = 0

    for idx, (start, end) in enumerate(span_ticks):
        span_dur = max(0, end - start)
        span_local_start = offset
        span_local_end = min(max_dur, offset + span_dur)
        offset += span_dur

        if span_local_end <= span_local_start:
            continue

        if end_global == start_global:
            if allow_point and start <= start_global_ticks < end:
                loc_s = span_local_start + start_global_ticks - start
                loc_e = min(span_local_end, loc_s + seconds_to_ticks(0.05))
                if loc_e > loc_s:
                    pieces.append((idx, loc_s, loc_e))
            continue

        inter_s = max(start_global_ticks, start)
        inter_e = min(end_global_ticks, end)
        if inter_e <= inter_s:
            continue

        loc_s = span_local_start + inter_s - start
        loc_e = min(span_local_end, span_local_start + inter_e - start)
        if loc_e > loc_s:
            pieces.append((idx, loc_s, loc_e))

    if not pieces:
        return []

    if coalesce_contiguous and len(pieces) > 1:
        tolerance = seconds_to_ticks(0.001)
        merged = [pieces[0]]
        for idx, loc_s, loc_e in pieces[1:]:
            prev_idx, prev_s, prev_e = merged[-1]
            if (
                idx == prev_idx + 1
                and abs(span_ticks[idx][0] - span_ticks[prev_idx][1]) <= tolerance
                and abs(loc_s - prev_e) <= tolerance
            ):
                merged[-1] = (idx, prev_s, loc_e)
            else:
                merged.append((idx, loc_s, loc_e))
        pieces = merged

    return [(ticks_to_seconds(loc_s), ticks_to_seconds(loc_e)) for _, loc_s, loc_e in pieces]


def total_spans_duration(spans: list[ClipSpan]) -> float:
    """Return total stitched duration across ordered `ClipSpan` items."""
    return ticks_to_seconds(
        sum(max(0, seconds_to_ticks(sp.end) - seconds_to_ticks(sp.start)) for sp in spans)
    )


def compute_clip_trim_bounds(
    spans: list[ClipSpan],
    *,
    source_duration_sec: float = 0.0,
    min_span_sec: float = 1.0,
) -> dict[str, float]:
    """Compute valid outer trim bounds respecting single-span and multi-span jump-cut clips."""
    if not spans:
        raise ValueError("Clip must contain at least one span")
    first = spans[0]
    last = spans[-1]
    min_span = seconds_to_ticks(min_span_sec)
    source_duration = max(0, seconds_to_ticks(source_duration_sec))
    max_start = max(0, seconds_to_ticks(first.end) - min_span)
    min_end = seconds_to_ticks(last.start) + min_span
    max_end = (
        source_duration if source_duration_sec > 0.0
        else max(seconds_to_ticks(last.end) + seconds_to_ticks(60.0), min_end + TIMELINE_TICKS_PER_SEC)
    )
    return {
        "source_duration_sec": ticks_to_seconds(source_duration),
        "min_trim_start_sec": 0.0,
        "max_trim_start_sec": ticks_to_seconds(max_start),
        "min_trim_end_sec": ticks_to_seconds(min_end),
        "max_trim_end_sec": ticks_to_seconds(max(max_end, min_end)),
    }


def apply_clip_trim_overrides(
    spans: list[ClipSpan],
    overrides: ClipOverrides | None,
    *,
    source_duration_sec: float = 0.0,
    min_span_sec: float = 1.0,
) -> list[ClipSpan]:
    """Apply `trim_start_sec` to `spans[0].start` and `trim_end_sec` to `spans[-1].end`, keeping interior spans intact."""
    if not spans:
        raise ValueError("Clip must contain at least one span")
    cloned = [sp.model_copy(deep=True) for sp in spans]
    if overrides is None:
        return cloned

    new_start = seconds_to_ticks(
        cloned[0].start if overrides.trim_start_sec is None else overrides.trim_start_sec
    )
    new_end = seconds_to_ticks(
        cloned[-1].end if overrides.trim_end_sec is None else overrides.trim_end_sec
    )
    min_span = seconds_to_ticks(min_span_sec)
    first_end = seconds_to_ticks(cloned[0].end)
    last_start = seconds_to_ticks(cloned[-1].start)

    if new_start < 0:
        raise ValueError("trim_start_sec must be >= 0.0")
    if source_duration_sec > 0.0 and new_end > seconds_to_ticks(source_duration_sec):
        raise ValueError(
            f"trim_end_sec ({ticks_to_seconds(new_end):.3f}s) exceeds source duration ({source_duration_sec:.3f}s)"
        )

    if len(cloned) == 1:
        if new_end - new_start < min_span:
            raise ValueError(
                f"Trimmed span duration ({ticks_to_seconds(new_end - new_start):.3f}s) must be at least {min_span_sec:.1f}s"
            )
    elif first_end - new_start < min_span:
        raise ValueError(
            f"trim_start_sec ({ticks_to_seconds(new_start):.3f}s) must be <= spans[0].end - "
            f"{min_span_sec:.1f}s ({ticks_to_seconds(first_end - min_span):.3f}s)"
        )
    elif new_end - last_start < min_span:
        raise ValueError(
            f"trim_end_sec ({ticks_to_seconds(new_end):.3f}s) must be >= spans[-1].start + "
            f"{min_span_sec:.1f}s ({ticks_to_seconds(last_start + min_span):.3f}s)"
        )
    if overrides.trim_start_sec is not None:
        cloned[0].start = ticks_to_seconds(new_start)
    if overrides.trim_end_sec is not None:
        cloned[-1].end = ticks_to_seconds(new_end)
    return cloned


class ClipCandidate(BaseModel):
    """Single curated highlight clip selected by Block 3 (`curator`)."""

    clip_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    hook: str = Field(min_length=1)
    virality_score: int = Field(ge=0, le=100)
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    segment_ids: list[str] = Field(min_length=1)
    spans: list[ClipSpan] = Field(default_factory=list)
    suggested_framing: FramingMode | None = None
    broll_queries: list[str] = Field(default_factory=list)
    reason: str | None = None
    social_caption: str | None = None
    hashtags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_bounds(self) -> "ClipCandidate":
        if self.end <= self.start:
            raise ValueError("Clip end timestamp must be strictly greater than start")
        if not self.spans:
            self.spans = [
                ClipSpan(start=self.start, end=self.end, segment_ids=list(self.segment_ids))
            ]
        return self


class ClipsPlanArtifact(BaseModel):
    """Block 3 (`curator`) output stored at `03_clips_plan.json`."""

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    target_max_clips: int | None = Field(default=None, ge=1, le=100)
    billing_key: str | None = None
    clips: list[ClipCandidate] = Field(min_length=1)


class RawClipItem(BaseModel):
    """Fetched segment metadata for one clip from Block 4 (`clip_fetcher`)."""

    clip_id: str = Field(min_length=1)
    raw_path: str = Field(min_length=1)
    buffer_start_sec: float = Field(ge=0.0)
    buffer_end_sec: float = Field(gt=0.0)
    trim_start_sec: float = Field(ge=0.0)
    trim_end_sec: float = Field(gt=0.0)
    spans: list[ClipSpan] = Field(default_factory=list)
    video_width: int | None = None
    video_height: int | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> "RawClipItem":
        if self.buffer_end_sec <= self.buffer_start_sec:
            raise ValueError("buffer_end_sec must be greater than buffer_start_sec")
        if self.trim_end_sec <= self.trim_start_sec:
            raise ValueError("trim_end_sec must be greater than trim_start_sec")
        return self


class SkippedClipItem(BaseModel):
    """Unrecoverable clip isolated by Block 4 Tier 3 self-healing without failing the job."""

    clip_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class RawClipsArtifact(BaseModel):
    """Block 4 (`clip_fetcher`) manifest stored at `04_clips_raw.json`."""

    fetcher_adapter: str = Field(min_length=1)
    clips: list[RawClipItem] = Field(min_length=1)
    skipped_clips: list[SkippedClipItem] = Field(default_factory=list)


class CropRegion(BaseModel):
    """Normalized crop bounding box (0.0..1.0) in source video coordinates."""

    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)


class CropShot(BaseModel):
    """Discrete camera shot framing directive for FFmpeg rendering."""

    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    layout: CropLayout
    regions: list[CropRegion] = Field(min_length=1)
    active_speaker: str | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> "CropShot":
        if self.end <= self.start:
            raise ValueError("Shot end timestamp must be strictly greater than start")
        return self


class ClipCropPlan(BaseModel):
    """Shot-by-shot crop plan for a single clip."""

    clip_id: str = Field(min_length=1)
    source_width: int = Field(gt=0)
    source_height: int = Field(gt=0)
    shots: list[CropShot] = Field(min_length=1)


class CropPlanArtifact(BaseModel):
    """Block 5 (`reframer`) output stored at `04_crop_plan.json`."""

    reframer_adapter: str = Field(min_length=1)
    plans: list[ClipCropPlan] = Field(min_length=1)


class RenderedClipItem(BaseModel):
    """Final rendered vertical clip metadata from Block 6 (`renderer`)."""

    clip_id: str = Field(min_length=1)
    subtitle_path: str = Field(min_length=1)
    output_path: str = Field(min_length=1)
    poster_path: str | None = None
    duration_sec: float = Field(gt=0.0)
    file_size_bytes: int = Field(ge=0)
    billing_key: str | None = None


class RenderManifestArtifact(BaseModel):
    """Block 6 (`renderer`) output stored at `06_render_manifest.json`."""

    renderer_adapter: str = Field(min_length=1)
    outputs: list[RenderedClipItem] = Field(min_length=1)
