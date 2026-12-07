# Tasks

## 1. Prompt Pacing & Timestamp Guidance

- [x] 1.1 Add `compute_segment_density_hint`, strengthen `build_system_prompt` Rule #2 (`end_sec - start_sec` arithmetic and `S001..S018` example span), and inject the pacing hint in `kizoven-api/app/blocks/curator.py`; verify with unit tests in `kizoven-api/tests/test_curator.py`.

## 2. Multi-Clip Short-Clip Fallback & Bounded Repair Retry

- [x] 2.1 Implement `short_fallback_items` multi-clip preservation and `min_clips` mixed top-up in `resolve_clips_from_llm_json` (while still excluding `< 5s` micro-clips and ceiling-truncated stubs) in `kizoven-api/app/blocks/curator.py`; verify with unit tests in `kizoven-api/tests/test_curator.py`.
- [x] 2.2 Implement `_inspect_duration_compliance` and bounded 1× repair retry with graceful error degradation in `LiveCuratorAdapter._call_gemini` (`kizoven-api/app/blocks/curator.py`); verify with unit tests in `kizoven-api/tests/test_curator.py`.

## 3. Tracking & Integration Verification

- [x] 3.1 Remove the resolved Block 3 duration adherence item from `docs/temporary/INBOX.md` while keeping open items intact.
- [x] 3.2 Run full `kizoven-api` pytest suite (`.venv/bin/python -m pytest`) and confirm all tests pass.
- [x] 3.3 Restart `kizoven-api.service` and re-run live Block 3 (`curator`) on `job_20261207_053052_c64578`, inspecting `03_clips_plan.json` for improved multi-clip / duration compliance.

## Workflow follow-up

- Archive the change via `openspec archive` and commit locally after user approval before moving to Inbox Item #3.
