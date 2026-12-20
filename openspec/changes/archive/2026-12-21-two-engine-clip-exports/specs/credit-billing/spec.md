# Spec Delta

## MODIFIED Requirements

### Requirement: Render Charge Per Selected Clip

The system SHALL charge the render fee per clip by `output_resolution` when clip rendering starts: when the owner confirms clip selection in Review Mode, or when analysis finishes in Auto Mode. The charge for a set of clips SHALL be a single atomic operation that either debits all clips or none.

#### Scenario: Review Mode selection is charged before rendering
- **WHEN** the owner selects `n` clips via `POST /api/jobs/{job_id}/select-clips` and holds at least `n` times the resolution's render rate
- **THEN** the system debits `n` times that rate with one `charge` entry per clip and then dispatches per-clip exports for Blocks 4-6

#### Scenario: Insufficient credits at clip selection
- **WHEN** the owner submits a selection whose total render fee exceeds the balance
- **THEN** the system responds `402 Payment Required` with error code `insufficient_credits`, leaves the selection and the balance unchanged, and keeps the job awaiting selection

#### Scenario: Insufficient credits in Auto Mode after analysis
- **WHEN** an Auto Mode job finishes analysis and the owner cannot afford rendering all planned clips
- **THEN** the system renders nothing, issues no render charge, keeps the analysis charge, preserves all curated draft clips, and transitions the job to `awaiting_selection` with `auto_export_paused_reason` / `error_code` set to `insufficient_credits`

#### Scenario: Re-render uses the normal render rate
- **WHEN** the owner requests a clip re-render or retries a previously failed (and refunded) clip via `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` with sufficient credits
- **THEN** the system debits that clip's render rate once with a `charge` entry linked to the job and clip before enqueueing the per-clip export

#### Scenario: Insufficient credits for re-render
- **WHEN** the owner requests a re-render without enough credits
- **THEN** the system responds `402 Payment Required` with error code `insufficient_credits` and changes neither the clip state nor the balance
