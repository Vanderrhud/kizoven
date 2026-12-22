"""Deterministic dry-run stub adapters for all 6 Lego blocks."""

from app.tools.clipper.blocks.base import BlockAdapter, BlockContext, BlockRegistry
from app.tools.clipper.contracts.schemas import (
    ClipCandidate,
    ClipCropPlan,
    ClipsPlanArtifact,
    CropPlanArtifact,
    CropRegion,
    CropShot,
    MetaArtifact,
    RawClipItem,
    RawClipsArtifact,
    RenderManifestArtifact,
    RenderedClipItem,
    TranscriptArtifact,
    TranscriptSegment,
    WordTimestamp,
)


class StubIngestorAdapter(BlockAdapter):
    block_name = "ingestor"
    adapter_name = "stub_ingestor"
    description = "Dry-run ingestor emitting sample 01_meta.json (Transcript-First mode)"
    mode = "stub"
    required_artifacts = ()
    output_artifact = "01_meta.json"

    def run(self, ctx: BlockContext) -> MetaArtifact:
        artifact = MetaArtifact(
            job_id=ctx.job_id,
            source_type=ctx.source_type,
            source_uri=ctx.source_uri,
            title=ctx.title or "Sample Podcast Episode (Dry Run)",
            duration_sec=3600.0,
            ingest_mode="transcript_first",
            caption_path=None,
            audio_path=None,
        )
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact


class StubTranscriberAdapter(BlockAdapter):
    block_name = "transcriber"
    adapter_name = "stub_transcriber"
    description = "Dry-run STT adapter emitting sample diarized 02_transcript.json"
    mode = "stub"
    required_artifacts = ("01_meta.json",)
    output_artifact = "02_transcript.json"

    def run(self, ctx: BlockContext) -> TranscriptArtifact:
        ctx.workspace.read_json_artifact("01_meta.json", MetaArtifact)
        artifact = TranscriptArtifact(
            provider="stub_deepgram",
            language="id",
            stage="word_precise",
            segments=[
                TranscriptSegment(
                    id="S001",
                    start=12.0,
                    end=27.5,
                    speaker="speaker_0",
                    text="Banyak orang kira kampanye clipper itu bakar uang, padahal ini arbitrase perhatian.",
                    words=[
                        WordTimestamp(word="Banyak", start=12.0, end=12.4, speaker="speaker_0"),
                        WordTimestamp(word="orang", start=12.45, end=12.8, speaker="speaker_0"),
                        WordTimestamp(word="kira", start=12.85, end=13.2, speaker="speaker_0"),
                        WordTimestamp(word="kampanye", start=13.25, end=13.9, speaker="speaker_0"),
                        WordTimestamp(word="clipper", start=13.95, end=14.4, speaker="speaker_0"),
                    ],
                ),
                TranscriptSegment(
                    id="S002",
                    start=27.8,
                    end=48.0,
                    speaker="speaker_1",
                    text="Betul, karena bayarnya cuma kalau tembus views minimal, risikonya hampir nol.",
                    words=[
                        WordTimestamp(word="Betul,", start=27.8, end=28.2, speaker="speaker_1"),
                        WordTimestamp(word="karena", start=28.25, end=28.6, speaker="speaker_1"),
                        WordTimestamp(word="bayarnya", start=28.65, end=29.1, speaker="speaker_1"),
                        WordTimestamp(word="cuma", start=29.15, end=29.4, speaker="speaker_1"),
                        WordTimestamp(word="kalau", start=29.45, end=29.8, speaker="speaker_1"),
                    ],
                ),
            ],
        )
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact


class StubCuratorAdapter(BlockAdapter):
    block_name = "curator"
    adapter_name = "stub_curator"
    description = "Dry-run LLM curator emitting sample highlight plan in 03_clips_plan.json"
    mode = "stub"
    required_artifacts = ("02_transcript.json",)
    output_artifact = "03_clips_plan.json"

    def run(self, ctx: BlockContext) -> ClipsPlanArtifact:
        transcript = ctx.workspace.read_json_artifact(
            "02_transcript.json", TranscriptArtifact
        )
        first = transcript.segments[0]
        last = transcript.segments[-1]
        artifact = ClipsPlanArtifact(
            billing_key=ctx.billing_keys.get(""),
            provider="stub_llm",
            model="stub-curator",
            clips=[
                ClipCandidate(
                    clip_id="clip_01",
                    title="Rahasia Bisnis Clipper Bukan Bakar Uang",
                    hook="Banyak orang kira kampanye clipper itu bakar uang...",
                    virality_score=88,
                    start=first.start,
                    end=last.end,
                    segment_ids=[seg.id for seg in transcript.segments],
                    broll_queries=["podcast studio microphone", "social media analytics"],
                )
            ],
        )
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact


class StubClipFetcherAdapter(BlockAdapter):
    block_name = "clip_fetcher"
    adapter_name = "stub_clip_fetcher"
    description = "Dry-run segment fetcher emitting sample 04_clips_raw.json"
    mode = "stub"
    required_artifacts = ("01_meta.json", "03_clips_plan.json")
    output_artifact = "04_clips_raw.json"

    def run(self, ctx: BlockContext) -> RawClipsArtifact:
        plan = ctx.workspace.read_json_artifact("03_clips_plan.json", ClipsPlanArtifact)
        items = [
            RawClipItem(
                clip_id=clip.clip_id,
                raw_path=f"clips_raw/{clip.clip_id}.mp4",
                buffer_start_sec=max(0.0, clip.start - 5.0),
                buffer_end_sec=clip.end + 5.0,
                trim_start_sec=clip.start,
                trim_end_sec=clip.end,
            )
            for clip in plan.clips
        ]
        artifact = RawClipsArtifact(fetcher_adapter=self.adapter_name, clips=items)
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact


class StubReframerAdapter(BlockAdapter):
    block_name = "reframer"
    adapter_name = "stub_reframer"
    description = "Dry-run reframer emitting discrete single/split-screen shots in 04_crop_plan.json"
    mode = "stub"
    required_artifacts = ("02_transcript.json", "04_clips_raw.json")
    output_artifact = "04_crop_plan.json"

    def run(self, ctx: BlockContext) -> CropPlanArtifact:
        raw_clips = ctx.workspace.read_json_artifact("04_clips_raw.json", RawClipsArtifact)
        plans: list[ClipCropPlan] = []
        for item in raw_clips.clips:
            mid = (item.trim_start_sec + item.trim_end_sec) / 2.0
            plans.append(
                ClipCropPlan(
                    clip_id=item.clip_id,
                    source_width=1920,
                    source_height=1080,
                    shots=[
                        CropShot(
                            start=item.trim_start_sec,
                            end=mid,
                            layout="single_face",
                            active_speaker="speaker_0",
                            regions=[CropRegion(x=0.15, y=0.0, width=0.316, height=1.0)],
                        ),
                        CropShot(
                            start=mid,
                            end=item.trim_end_sec,
                            layout="split_screen",
                            active_speaker="speaker_1",
                            regions=[
                                CropRegion(x=0.10, y=0.0, width=0.35, height=1.0),
                                CropRegion(x=0.55, y=0.0, width=0.35, height=1.0),
                            ],
                        ),
                    ],
                )
            )
        artifact = CropPlanArtifact(reframer_adapter=self.adapter_name, plans=plans)
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact


class StubRendererAdapter(BlockAdapter):
    block_name = "renderer"
    adapter_name = "stub_renderer"
    description = "Dry-run renderer emitting sample 06_render_manifest.json without running FFmpeg"
    mode = "stub"
    required_artifacts = ("02_transcript.json", "04_crop_plan.json")
    output_artifact = "06_render_manifest.json"

    def run(self, ctx: BlockContext) -> RenderManifestArtifact:
        crop_plan = ctx.workspace.read_json_artifact("04_crop_plan.json", CropPlanArtifact)
        outputs: list[RenderedClipItem] = []
        for plan in crop_plan.plans:
            duration = max(0.1, plan.shots[-1].end - plan.shots[0].start)
            outputs.append(
                RenderedClipItem(
                    clip_id=plan.clip_id,
                    subtitle_path=f"output/{plan.clip_id}.ass",
                    output_path=f"output/{plan.clip_id}.mp4",
                    duration_sec=round(duration, 2),
                    file_size_bytes=0,
                    billing_key=ctx.billing_keys.get(plan.clip_id),
                )
            )
        artifact = RenderManifestArtifact(
            renderer_adapter=self.adapter_name, outputs=outputs
        )
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact


def create_default_registry(settings: object | None = None) -> BlockRegistry:
    """Create the default BlockRegistry with all 6 Lego blocks in Live mode."""
    from app.tools.clipper.blocks.clip_fetcher import LiveClipFetcherAdapter
    from app.tools.clipper.blocks.curator import LiveCuratorAdapter
    from app.tools.clipper.blocks.ingestor import LiveIngestorAdapter
    from app.tools.clipper.blocks.reframer import LiveReframerAdapter
    from app.tools.clipper.blocks.renderer import LiveRendererAdapter
    from app.tools.clipper.blocks.transcriber import LiveTranscriberAdapter

    cookies_path = getattr(settings, "ytdlp_cookies_path", None) if settings else None
    proxy = str(getattr(settings, "ytdlp_proxy", "") or "") if settings else ""
    timeout_sec = getattr(settings, "ingestor_timeout_sec", 180) if settings else 180
    probe_timeout_sec = getattr(settings, "probe_timeout_sec", 25) if settings else 25
    min_dur = getattr(settings, "min_source_duration_sec", 10.0) if settings else 10.0
    max_dur = getattr(settings, "max_source_duration_sec", 10800.0) if settings else 10800.0

    registry = BlockRegistry()
    # Block 1: LiveIngestorAdapter active, StubIngestorAdapter kept available
    registry.register(StubIngestorAdapter(), activate=False)
    registry.register(
        LiveIngestorAdapter(
            cookies_path=cookies_path,
            proxy=proxy,
            timeout_sec=timeout_sec,
            probe_timeout_sec=probe_timeout_sec,
            min_duration_sec=min_dur,
            max_duration_sec=max_dur,
        ),
        activate=True,
    )
    # Block 2: LiveTranscriberAdapter active, StubTranscriberAdapter kept available
    registry.register(StubTranscriberAdapter(), activate=False)
    registry.register(LiveTranscriberAdapter(), activate=True)

    # Block 3: LiveCuratorAdapter active, StubCuratorAdapter kept available
    registry.register(StubCuratorAdapter(), activate=False)
    registry.register(LiveCuratorAdapter(), activate=True)

    # Block 4: LiveClipFetcherAdapter active, StubClipFetcherAdapter kept available
    registry.register(StubClipFetcherAdapter(), activate=False)
    registry.register(LiveClipFetcherAdapter(), activate=True)

    # Block 5: LiveReframerAdapter active, StubReframerAdapter kept available
    registry.register(StubReframerAdapter(), activate=False)
    registry.register(LiveReframerAdapter(), activate=True)

    # Block 6: LiveRendererAdapter active, StubRendererAdapter kept available
    registry.register(StubRendererAdapter(), activate=False)
    registry.register(LiveRendererAdapter(), activate=True)
    return registry
