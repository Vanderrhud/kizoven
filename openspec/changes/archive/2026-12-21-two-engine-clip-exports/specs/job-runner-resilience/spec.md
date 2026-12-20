# Spec Delta

## MODIFIED Requirements

### Requirement: Concurrent Single-Clip Rerender Override and Queue Serialization

The system MUST preserve committed `job_clips.overrides` on single-clip completion, deduplicate unclaimed per-clip queue entries per `(job_id, clip_id)` action, serialize job-wide items per `job_id`, serialize per-clip exports per `(job_id, clip_id)` with per-queue-item leases so sibling clips run in parallel up to `max_sandboxes`, and keep `render_status = 'rendering'` while another export for that clip is queued.

#### Scenario: Concurrent clip PATCH overrides survive rerender completion
- **WHEN** a `PATCH` request updates and commits `job_clips.overrides` while a single-clip export or re-render is already running on an earlier frozen revision
- **THEN** persisting the completed single-clip render summary updates media metadata and status without overwriting the newer committed `overrides`

#### Scenario: Follow-up rerender enqueues while identical action is claimed
- **WHEN** an earlier per-clip export or `rerender_clip` queue entry is already `claimed` and a follow-up re-render for the same clip is submitted
- **THEN** the system inserts a new `queued` entry for the follow-up request, while duplicate submissions against an unclaimed `queued` entry with the same action continue to deduplicate

#### Scenario: Per-job queue serialization prevents concurrent claims on one job
- **WHEN** a job already has a `claimed` job-wide item (such as analysis or `run_block`) and another `queued` item exists for the same `job_id` alongside queued items for other jobs
- **THEN** queue claiming skips the second item for the busy `job_id` until the job-wide `claimed` item completes while claiming items for other jobs up to `max_sandboxes`

#### Scenario: Sibling clip exports for one job run in parallel with per-clip serialization
- **WHEN** a job has two queued per-clip export items (`clip_01` and `clip_02`) alongside available worker capacity (`max_sandboxes >= 2`) and no job-wide item is claimed for that job
- **THEN** queue claiming claims both `clip_01` and `clip_02` concurrently with distinct per-queue-item leases while a second queued item for `clip_01` waits until `clip_01`'s active claim finishes

#### Scenario: Pending queued rerender keeps clip in rendering state until final run finishes
- **WHEN** an in-flight single-clip export or re-render finishes or fails while a newer `queued` export item for the same `(job_id, clip_id)` remains pending in `job_queue`
- **THEN** the clip row remains `render_status = 'rendering'` with `render_error = NULL` until the final queued export completes or fails

## ADDED Requirements

### Requirement: Concurrency-Safe Shared Manifest Merging Across Parallel Clip Exports

When multiple clips of the same `job_id` execute Blocks 4–6 in parallel, attempt-scoped artifact staging and updates to shared job manifests (`04_clips_raw.json`, `04_crop_plan.json`, `06_render_manifest.json`) MUST be serialized per `job_id` and fenced against each export's active lease so parallel sibling clips never overwrite or drop each other's entries.

#### Scenario: Two sibling clips exporting concurrently both appear in published manifests

- **WHEN** `clip_01` and `clip_02` for the same `job_id` execute Blocks 4–6 concurrently and both succeed
- **THEN** `04_clips_raw.json`, `04_crop_plan.json`, and `06_render_manifest.json` contain valid entries for both `clip_01` and `clip_02` with neither clip clobbering the other
