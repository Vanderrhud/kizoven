"""Unit and integration tests for Live Block 5 (`reframer`): YuNet Mouth ROI, Motion/Saliency Fallback, & Sub-Interval Tracking."""

import subprocess
from pathlib import Path

import cv2
import numpy as np

from app.tools.clipper.blocks.base import BlockContext
from app.tools.clipper.blocks.reframer import (
    LiveReframerAdapter,
    _extract_clip_local_speaker_boundaries,
    build_shot_from_faces,
    detect_motion_saliency_center,
    merge_deadzone_shots,
    partition_shot_intervals,
    select_active_speaker_face_center,
    select_dominant_face_center,
)
from app.tools.clipper.contracts.schemas import (
    ClipCandidate,
    ClipCropPlan,
    ClipOverrides,
    ClipSpan,
    ClipsPlanArtifact,
    CropPlanArtifact,
    CropRegion,
    CropShot,
    JobConfig,
    RawClipItem,
    RawClipsArtifact,
    TranscriptArtifact,
    TranscriptSegment,
)
from app.platform.storage.workspace import JobWorkspace


def test_partition_shot_intervals_enforces_hysteresis_and_splits_long_shots() -> None:
    # Without sub-interval splitting -> enforces hysteresis
    hyst = partition_shot_intervals(
        10.0, 20.0, [10.8, 15.0, 19.2], min_shot_sec=2.0, max_static_shot_sec=None
    )
    assert hyst == [(10.0, 15.0), (15.0, 20.0)]

    # Long 10s static shot (> 4.0s) automatically splits into ~2.5-3.0s sub-intervals
    subs = partition_shot_intervals(0.0, 10.0, [], min_shot_sec=2.0, max_static_shot_sec=4.0)
    assert len(subs) >= 3
    assert subs[0][0] == 0.0
    assert subs[-1][1] == 10.0
    assert all((b - a) <= 4.0 for a, b in subs)


def test_yunet_mouth_roi_active_speaker_and_memory_tie_breaker() -> None:
    # Build two 640x360 frames with 2 faces:
    # - Face A (left, x=110..210, w=100, center=0.25): slightly LARGER but PASSIVE (zero mouth change)
    # - Face B (right, x=435..525, w=90, center=0.75): slightly smaller but SPEAKING (mouth opens/changes)
    frame_t = np.full((360, 640, 3), 120, dtype=np.uint8)
    frame_t100 = frame_t.copy()

    # Draw closed mouth on Face B at t, open bright mouth on Face B at t + 100ms
    cv2.rectangle(frame_t, (465, 195), (495, 205), (40, 40, 40), -1)
    cv2.rectangle(frame_t100, (462, 188), (498, 212), (240, 240, 240), -1)

    # YuNet 15-element format: [x, y, w, h, re_x, re_y, le_x, le_y, nose_x, nose_y, rm_x, rm_y, lm_x, lm_y, score]
    det_passive = [110.0, 100.0, 100.0, 120.0, 140.0, 140.0, 180.0, 140.0, 160.0, 170.0, 145.0, 198.0, 175.0, 198.0, 0.95]
    det_speaker_t = [435.0, 105.0, 90.0, 110.0, 460.0, 140.0, 500.0, 140.0, 480.0, 170.0, 468.0, 200.0, 492.0, 200.0, 0.94]
    det_speaker_t100 = [435.0, 105.0, 90.0, 110.0, 460.0, 140.0, 500.0, 140.0, 480.0, 170.0, 462.0, 200.0, 498.0, 200.0, 0.94]

    memory: dict[str, float] = {}
    chosen_x = select_active_speaker_face_center(
        frame_t=frame_t,
        detections_t=[det_passive, det_speaker_t],
        frame_t100=frame_t100,
        detections_t100=[det_passive, det_speaker_t100],
        active_speaker="speaker_1",
        speaker_x_memory=memory,
    )
    assert chosen_x is not None
    assert abs(chosen_x - 0.75) < 0.02
    assert "speaker_1" in memory

    # Tie-breaker on quiet 2-face frame uses speaker_x_memory for speaker_1
    quiet_choice = select_active_speaker_face_center(
        frame_t=frame_t,
        detections_t=[det_passive, det_speaker_t],
        frame_t100=frame_t,  # zero motion on both
        detections_t100=[det_passive, det_speaker_t],
        active_speaker="speaker_1",
        speaker_x_memory=memory,
    )
    assert quiet_choice is not None
    assert abs(quiet_choice - 0.75) < 0.02

    # 1-face close-up ALWAYS locks directly to that single face regardless of memory
    single_choice = select_active_speaker_face_center(
        frame_t=frame_t,
        detections_t=[det_passive],
        frame_t100=frame_t,
        detections_t100=[det_passive],
        active_speaker="speaker_1",
        speaker_x_memory=memory,
    )
    assert single_choice is not None
    assert abs(single_choice - 0.25) < 0.02


def test_motion_and_saliency_fallback_brain_tracks_localized_action() -> None:
    # Uniform flat frames -> returns None (safe center_crop fallback)
    flat_a = np.full((360, 640, 3), 100, dtype=np.uint8)
    flat_b = flat_a.copy()
    assert detect_motion_saliency_center(flat_a, flat_b) is None

    # Strong localized moving object on right side (x ~ 500/640 = 0.78)
    act_a = np.full((360, 640, 3), 30, dtype=np.uint8)
    act_b = act_a.copy()
    cv2.rectangle(act_a, (470, 110), (530, 250), (240, 240, 240), -1)
    cv2.rectangle(act_b, (485, 115), (545, 255), (255, 255, 255), -1)
    cx = detect_motion_saliency_center(act_a, act_b)
    assert cx is not None
    assert 0.68 <= cx <= 0.88


def test_build_shot_from_faces_and_select_dominant_face_center() -> None:
    no_split = build_shot_from_faces(
        start=0.0,
        end=5.0,
        face_centers_x=[0.25, 0.75],
        source_width=1920,
        source_height=1080,
        active_speaker="speaker_0",
    )
    assert no_split.layout == "single_face"
    assert abs((no_split.regions[0].x + no_split.regions[0].width / 2.0) - 0.25) < 0.02

    detections = [
        [500.0, 100.0, 20.0, 25.0],
        [200.0, 80.0, 80.0, 90.0],
        [450.0, 90.0, 45.0, 50.0],
    ]
    dom = select_dominant_face_center(detections, frame_width=640)
    assert dom is not None and abs(dom - 0.375) < 0.005
    assert select_dominant_face_center([[100.0, 50.0, 15.0, 15.0]], frame_width=640) is None


def test_merge_deadzone_shots_stabilizes_small_shifts_and_tracks_walking() -> None:
    s1 = CropShot(
        start=0.0,
        end=3.0,
        layout="single_face",
        regions=[CropRegion(x=0.25, y=0.0, width=0.3164, height=1.0)],
    )
    s2 = CropShot(
        start=3.0,
        end=6.0,
        layout="single_face",
        regions=[CropRegion(x=0.28, y=0.0, width=0.3164, height=1.0)],
    )
    s3 = CropShot(
        start=6.0,
        end=10.0,
        layout="single_face",
        regions=[CropRegion(x=0.60, y=0.0, width=0.3164, height=1.0)],
    )
    merged = merge_deadzone_shots([s1, s2, s3], deadzone=0.06)
    assert len(merged) == 2
    assert merged[0].start == 0.0 and merged[0].end == 6.0
    assert merged[1].start == 6.0 and merged[1].end == 10.0


def test_live_reframer_clip_local_and_suggested_framing_consistency(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path / "jobs", "job_ref_01")
    ws.ensure_dirs()
    clip_mp4 = ws.resolve_artifact_path("clips_raw/clip_01.mp4")

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=640x360:d=2.0",
            "-f", "lavfi", "-i", "color=c=red:s=640x360:d=2.0",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast",
            str(clip_mp4),
        ],
        check=True,
        capture_output=True,
    )

    ws.write_json_artifact(
        "02_transcript.json",
        TranscriptArtifact(
            provider="deepgram",
            language="id",
            stage="word_precise",
            segments=[
                TranscriptSegment(id="S001", start=10.0, end=12.0, text="Bagian satu", speaker="speaker_0"),
                TranscriptSegment(id="S002", start=12.0, end=14.0, text="Bagian dua", speaker="speaker_1"),
            ],
        ),
    )
    ws.write_json_artifact(
        "04_clips_raw.json",
        RawClipsArtifact(
            fetcher_adapter="ytdlp_ffmpeg_clip_fetcher",
            clips=[
                RawClipItem(
                    clip_id="clip_01",
                    raw_path="clips_raw/clip_01.mp4",
                    buffer_start_sec=10.0,
                    buffer_end_sec=14.0,
                    trim_start_sec=10.0,
                    trim_end_sec=14.0,
                    spans=[ClipSpan(start=10.0, end=14.0, segment_ids=["S001", "S002"])],
                )
            ],
        ),
    )

    adapter = LiveReframerAdapter()
    ctx = BlockContext(
        job_id="job_ref_01",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_ref_01/input.mp4",
        title="Reframe Test",
        workspace=ws,
    )
    out = adapter.run(ctx)
    assert isinstance(out, CropPlanArtifact)
    plan = out.plans[0]
    assert plan.shots[0].start == 0.0  # clip-local timeline!
    assert plan.shots[-1].end == 4.0
    assert plan.shots[0].layout == "center_crop"

    # Honor clip.suggested_framing == "fit_blur" from 03_clips_plan.json (1 clip = 1 framing mode)
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            clips=[
                ClipCandidate(
                    clip_id="clip_01",
                    title="Wide Chart",
                    hook="Look at this chart",
                    virality_score=90,
                    start=10.0,
                    end=14.0,
                    segment_ids=["S001", "S002"],
                    suggested_framing="fit_blur",
                )
            ],
        ),
    )
    out_suggested = adapter.run(ctx)
    assert all(s.layout == "fit_blur" for s in out_suggested.plans[0].shots)

    # Targeted single-clip reframe with override switches clip_01 without losing sibling clip_02
    ws.write_json_artifact(
        "04_crop_plan.json",
        CropPlanArtifact(
            reframer_adapter="scene_face_reframer",
            plans=[
                out_suggested.plans[0],
                ClipCropPlan(
                    clip_id="clip_02",
                    source_width=640,
                    source_height=360,
                    shots=[
                        CropShot(
                            start=0.0,
                            end=4.0,
                            layout="fit_blur",
                            regions=[CropRegion(x=0.0, y=0.0, width=1.0, height=1.0)],
                        )
                    ],
                ),
            ],
        ),
    )
    ctx_override = BlockContext(
        job_id="job_ref_sug",
        source_type="uploaded_media",
        source_uri="input.mp4",
        title="Suggested Framing",
        workspace=ws,
        target_clip_id="clip_01",
        clip_overrides=ClipOverrides(framing_mode="single_smart"),
    )
    merged = adapter.run(ctx_override)
    assert [p.clip_id for p in merged.plans] == ["clip_01", "clip_02"]
    assert all(s.layout != "fit_blur" for s in merged.plans[0].shots)
    assert merged.plans[1].shots[0].layout == "fit_blur"


def test_extract_clip_local_speaker_boundaries_intersects_per_span() -> None:
    # Two non-contiguous spans: [10..20] -> local [0..10], [35..45] -> local [10..20]
    spans = [
        ClipSpan(start=10.0, end=20.0, segment_ids=["S001", "S002"]),
        ClipSpan(start=35.0, end=45.0, segment_ids=["S004", "S005"]),
    ]
    tx = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            # Encloses entire Span 0 (5..22): must be preserved as (0.0, 10.0, "spk_A")
            TranscriptSegment(id="S001", start=5.0, end=22.0, text="Span zero", speaker="spk_A"),
            # Touches gap boundary only (20..35): must be ignored completely
            TranscriptSegment(id="S002", start=20.0, end=35.0, text="Gap chatter", speaker="spk_B"),
            # Starts in gap, ends inside Span 1 (30..40): starts at 10.0, not 0.0
            TranscriptSegment(id="S004", start=30.0, end=40.0, text="Enters span one", speaker="spk_B"),
            # Inside Span 1 (40..45)
            TranscriptSegment(id="S005", start=40.0, end=45.0, text="Ends span one", speaker="spk_A"),
        ],
    )
    cuts, local_spans = _extract_clip_local_speaker_boundaries(tx, spans, clip_dur=20.0)
    assert local_spans == [
        (0.0, 10.0, "spk_A"),
        (10.0, 15.0, "spk_B"),
        (15.0, 20.0, "spk_A"),
    ]
    assert cuts == [10.0, 15.0]

    # Hook-first out-of-order spans: [35..40] (local 0..5) before [10..20] (local 5..15)
    hook_first = [
        ClipSpan(start=35.0, end=40.0, segment_ids=["S004"]),
        ClipSpan(start=10.0, end=20.0, segment_ids=["S001"]),
    ]
    tx_hook = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(id="S001", start=10.0, end=20.0, text="Body", speaker="spk_A"),
            TranscriptSegment(id="S004", start=35.0, end=40.0, text="Hook", speaker="spk_B"),
        ],
    )
    hook_cuts, hook_locals = _extract_clip_local_speaker_boundaries(tx_hook, hook_first, clip_dur=15.0)
    assert hook_locals == [(0.0, 5.0, "spk_B"), (5.0, 15.0, "spk_A")]
    assert hook_cuts == [5.0]
