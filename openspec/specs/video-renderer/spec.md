# video-renderer Specification

## Purpose
Delivers live Block 6 (`renderer`) `.ass` word-level karaoke subtitle generation, single-pass FFmpeg 9:16 video rendering (`single_face`, `center_crop`, `fit_blur`, plus legacy `split_screen`) into `output/clip_XX.mp4`, and compact 9:16 JPEG poster extraction into `output/clip_XX.jpg`.

## Requirements

### Requirement: Live Block 6 adapter registration
The system SHALL register `ffmpeg_ass_renderer` (`mode: "live"`) as the default active adapter for Block 6 (`renderer`) while retaining `stub_renderer` (`mode: "stub"`) in the block's available adapters list.

#### Scenario: Querying Block 6 registration metadata
- **WHEN** a client requests `GET /api/blocks`
- **THEN** Block 6 (`renderer`) reports `active_adapter: "ffmpeg_ass_renderer"` and `mode: "live"`
- **AND** all 6 Lego blocks (`1..6`) report `mode: "live"` by default

### Requirement: Word-level karaoke `.ass` subtitle generation
For each clip in `04_clips_raw.json`, the live renderer SHALL map word timestamps onto clip-local `0.0s..clip_dur` via `map_global_to_clip_time(t_global, item.spans)` (discarding jump-cut gaps), strip non-speech noise tokens (`[AUDIENCE]`, `[MUSIC]`, `(Laughter)`, `♪`), compute cumulative centiseconds from `line_start`, and anchor intra-line pauses to spaces (`{\kf<word_cs>}word1{\k<gap_cs>} {\kf<next_word_cs>}word2`).

#### Scenario: Generating clip-relative `.ass` subtitles
- **WHEN** a contiguous or jump-cut clip has `spans` and `02_transcript.json` contains words inside those spans along with `[AUDIENCE SINGING]` or `♪` noise tokens and a `0.3s` (`30cs`) intra-line gap
- **THEN** the renderer strips the noise tokens, maps words via `map_global_to_clip_time` onto `0.0s..clip_dur`, anchors `{\k30} ` to the intra-line space character, and writes a valid `.ass` file

### Requirement: Single-pass FFmpeg 9:16 rendering and subtitle burn-in
For each clip, the live renderer SHALL render `clips_raw/<clip_id>.mp4` from `0.000s` for `clip_dur` via single-shot, True Multi-Shot (`trim`+`crop`+`concat`), or `fit_blur` filtergraphs, burn in `output/<clip_id>.ass` (adaptive `margin_v ~ 24%` for `fit_blur`), apply `-af loudnorm=I=-16:TP=-1.5:LRA=11 -ar 44100` when audio exists, and encode H.264/AAC MP4 to `output/<clip_id>.mp4`.

#### Scenario: Rendering a `single_face` or `center_crop` 9:16 vertical clip
- **WHEN** Block 6 runs on a clip whose `04_crop_plan.json` has one or more `single_face` or `center_crop` shots
- **THEN** the renderer executes the single-shot or multi-shot `concat` filtergraph with `-af loudnorm=I=-16:TP=-1.5:LRA=11` and `-ar 44100` (when audio is present) and produces a non-empty vertical 9:16 MP4 at `output/<clip_id>.mp4`

#### Scenario: Rendering a `split_screen` 9:16 vertical clip
- **WHEN** Block 6 runs on a clip whose `04_crop_plan.json` shot specifies `layout: "fit_blur"` (with adaptive `margin_v ~ 24%`) or legacy `split_screen`
- **THEN** the renderer composites the 9:16 vertical MP4 at `output/<clip_id>.mp4` and lists it in `06_render_manifest.json`

### Requirement: Silence-Gap Breaker (`> 0.7s`) and 4 configurable `.ass` subtitle presets
When grouping words into `.ass` caption lines, the renderer SHALL break to a new line whenever the silence gap exceeds `0.7s`, the word count reaches `words_per_caption` (default `4`), the combined line character length exceeds `~24` characters, a clause punctuation mark (`,`, `;`, `:`, `—`) is reached on a line with `>= 2` words, or the diarized `speaker` label changes (`w.speaker != cur[-1].speaker`).

#### Scenario: Breaking subtitle lines across a `> 0.7s` musical or silence gap
- **WHEN** word 1 ends at `2.0s` and word 2 starts at `5.0s` (`> 0.7s` silence gap), or `speaker` changes, or combined characters exceed `~24` characters, or a `>= 2`-word clause ends with `,`
- **THEN** `generate_ass_subtitles` closes the current `Dialogue:` event and starts a separate `Dialogue:` event for the next word

#### Scenario: Bypassing `ass=` filter when `subtitle_preset` is `none` or clip has no words
- **WHEN** Block 6 renders a clip with `subtitle_preset: "none"` or a musical clip with zero speech words after noise tag sanitization
- **THEN** `build_ffmpeg_filtergraph` omits the `ass=` filter and renders the video cleanly without subtitle burn-in failure

### Requirement: Targeted single-clip re-rendering with per-clip overrides, timestamp-anchored word edits, and merge-in-place
When executed with `target_clip_id` (and optional `ClipOverrides`), the live renderer SHALL render only `target_clip_id` using overridden `subtitle_preset` and `output_resolution`, apply `word_edits` matched by global `02_transcript.json` millisecond timestamps (`start_ms`, `end_ms`) where empty `text` omits the word from `.ass` generation, and merge the updated `RenderedClipItem` into the existing `06_render_manifest.json` without removing sibling clips.

#### Scenario: Applying a timestamp-anchored word typo fix and preset change on one clip
- **WHEN** `06_render_manifest.json` contains `clip_01` and `clip_02`, and Block 6 runs with `target_clip_id="clip_02"` and `ClipOverrides(subtitle_preset="boxed_highlight", word_edits=[WordEdit(start_ms=14200, end_ms=14550, text="Klipers")])`
- **THEN** Block 6 renders only `output/clip_02.ass` (with the corrected word and `boxed_highlight` style) and `output/clip_02.mp4`, and writes `06_render_manifest.json` preserving `clip_01` untouched

#### Scenario: Omitting a word from `.ass` captions when `WordEdit.text` is empty
- **WHEN** Block 6 renders a clip with a `WordEdit` whose `text` is `""` matching a word at `(start_ms, end_ms)`
- **THEN** that word is excluded from the generated `.ass` dialogue events while surrounding words retain accurate timing

### Requirement: Per-clip lightweight JPEG poster extraction
After rendering `output/<clip_id>.mp4` in both full runs and single-clip re-renders, the live renderer SHALL extract a compact 9:16 JPEG poster (`output/<clip_id>.jpg`) from the rendered MP4 and record `poster_path` in `06_render_manifest.json`, falling back to `poster_path: None` with a warning if poster extraction fails.

#### Scenario: Extracting poster thumbnails during full clip rendering
- **WHEN** Block 6 renders `output/clip_01.mp4` for a clip with duration `> 0.5s`
- **THEN** Block 6 extracts `output/clip_01.jpg` from `output/clip_01.mp4` (`360px` width, 9:16 aspect preserved) reflecting final framing and burned-in captions, and sets `poster_path: "output/clip_01.jpg"` in `06_render_manifest.json`

#### Scenario: Refreshing only the target poster on single-clip re-render
- **WHEN** `06_render_manifest.json` already contains `clip_01` and `clip_02`, and Block 6 runs with `target_clip_id="clip_02"`
- **THEN** Block 6 regenerates `output/clip_02.jpg` from the newly rendered `output/clip_02.mp4`, updates `clip_02.poster_path` in `06_render_manifest.json`, and leaves `clip_01` untouched

#### Scenario: Non-fatal fallback when poster extraction fails
- **WHEN** poster frame extraction fails or times out after `output/clip_01.mp4` has already been rendered
- **THEN** Block 6 logs a warning, ensures no broken partial `.jpg` remains, sets `poster_path: None` for `clip_01`, and completes rendering without failing the clip or job
