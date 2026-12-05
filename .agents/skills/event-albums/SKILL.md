---
name: event-albums
description: >-
  Inspect all non-screenshot photos and videos in the user's macOS Apple Photos / iCloud
  Photo Library (ignoring existing albums) via chronological contact sheets and a /swarm of
  vision workers, synthesize an optimal minimal Folder -> Album hierarchy, review via a
  local web UI, and non-destructively create folders/albums in Apple Photos via PhotoKit.
  Use this skill when the user wants to organize photos/videos by events/activities into
  clean, minimal albums.
---

# Event-Based Album Organization

This workflow ignores existing Apple Photos albums and separates **bottom-up full-library visual perception** from **top-down global taxonomy optimization**, achieving both speed and high-signal organization ("fewest folders × fewest albums × clearest recall") even when >50% of photos lack GPS metadata.

## Prerequisites & Alignment

1. Ensure `uv sync` and `./build_helper.sh` have been run, and Antigravity has **Full Disk Access**.
2. Confirm user preferences (defaults in parentheses if user approves a standard run):
   - **Scope**: Pure time-bound events only, OR events + 2–4 major recurring life themes? *(Default: events + few major themes)*
   - **Granularity tradeoff**: Minimal (3–5 folders / 15–25 albums), Balanced (4–6 folders / 25–45 albums), or Detailed (5–8 folders / 50+ albums)? *(Default: Balanced)*
   - **Writeback location**: Top-level in Photos, OR wrapped in an isolated root folder (e.g. `✨ 活動整理`)? *(Default: isolated root folder)*
   - **Worker model**: `gemini-4-hydrogen-low` (recommended for cost/speed) or user-specified model.

## Stage 0: Inventory, Thumbnails & Pilot Sheets

Run from repository root (never downloads iCloud originals; ignores existing albums):
```bash
uv run scripts/events/1_inventory.py
uv run scripts/events/2_thumbs_sheets.py --thumbs --pilot
```
- Report total photo/video counts, GPS coverage, and year/country breakdown to the user.
- Visually inspect `data/events/sheets/pilot_16a.jpg` and `pilot_16b.jpg` yourself to verify date/place headers and image legibility.

## Stage 1: Full-Library Micro-Event Perception (`/swarm`)

1. **Pilot (1 worker)**: Spawn `ev-1` with [references/worker_prompt.md](./references/worker_prompt.md) to annotate `pilot_16a` and `pilot_16b`, validate via `uv run scripts/events/3_validate.py pilot_16a pilot_16b`, and compare against your own visual reading.
2. **Build all chronological 4×4 sheets** (use `--per 12` only if pilot shows 16-cell legibility issues):
   ```bash
   uv run scripts/events/2_thumbs_sheets.py --per 16
   ```
3. **Dispatch parallel workers**: Split all `ev_XXXX` sheets across **4–6 workers** (~45–60 sheets each). Emphasize two rules from [references/worker_prompt.md](./references/worker_prompt.md):
   - Workers record faithful per-cell `kind`, `event_hint`, and `scene` — they do **NOT** design final album trees.
   - If a casual meal/street snap clearly occurred during an ongoing trip (same day/location as adjacent trip cells), tag it under that trip's `event_hint` (`kind: "event"`) so trips stay cohesive.
4. **Validate, Spot-check & Summarize**:
   ```bash
   uv run scripts/events/3_validate.py --all
   uv run scripts/events/4_timeline_summary.py --dump-low
   ```
   - Confirm `missing: 0` across all items.
   - Spot-check at least 2–4 sheets across different years with `read_file` against `data/events/results/ev_XXXX.json`.
   - If `recheck_uuids.json` is large (e.g. > 40 items), rebuild them with `--per 4 --prefix recheck --uuids-file data/events/recheck_uuids.json` for a quick second pass; otherwise release all finished workers and post `[done]` on the swarm board.

## Stage 2: Global Taxonomy Tradeoff Synthesis (Coordinator)

Read `data/events/timeline_digest.json` (especially `windows_ge3`, `blocks`, `top_events_global`, `top_themes_global`) and inspect any ambiguous multi-week trips or cross-date clusters directly against `data/events/media.json` + `annotations.json`.

Apply strict **Information Architecture Tradeoff Discipline**:
1. **Reject noise**: Exclude `utility` (documents, IDs, receipts, menus, rental room photos, memes), `casual`, and `unclear` from albums by default.
2. **Stitch multi-day trips**: Combine multi-day / multi-city trips into one album rather than splitting by day or city.
3. **Rescue delayed-save NoGPS photos**: Look for `NoGPS` clusters saved days/weeks after a trip with matching `event_hint`/scene and include them in the parent trip (set `core_range` in the spec so the compiler tags them `rescued_nogps` for highlighted user review).
4. **Enforce folder & album budgets**: Target **4–6 folders** (no 1-album folders) and **20–45 high-signal albums** (typically ≥ 8–10 items unless a major life milestone). Leave scattered 2–6 photo outings in the unassigned pool.
5. **Consistent naming**: Chronological prefix for timed events (`YYYY.MM Event Name`), concise descriptive title for multi-year themes.

Write a declarative `data/events/proposal_spec.json` following [references/proposal_spec_schema.md](./references/proposal_spec_schema.md), then compile and verify:
```bash
uv run scripts/events/5_proposal.py --apply-spec data/events/proposal_spec.json --stats
```
Confirm `dups=0` and `invalid=0`.

## Stage 3: Two-Gate Human Review & Safe PhotoKit Apply

1. **Launch Web UI**: Start `uv run app.py` (daemon) and verify `GET /events`, `GET /api/events/proposal`, `POST /api/events/apply` (`{"dry_run": true}`), and UI interactions (**NEVER click Apply or Delete during verification**).
2. **Gate 1 (Chat Tree Proposal)**: Present the concise Folder → Album tree table (counts, video counts, date ranges, rescued NoGPS counts, and intentionally excluded small events) plus 2–3 key tradeoff options (e.g. split vs. merge a long trip) so the user can adjust structure in chat or open `http://localhost:8765/events`.
3. **Gate 2 (Interactive Web UI & Single-Album Live Test)**:
   - Direct the user to `http://localhost:8765/events` to inspect thumbnails, filter `📌 跨日撈回`, check `±2 day` nearby unassigned photos, rename/merge/toggle albums, and preview the dry-run table.
   - Recommend clicking **「🚀 只寫入這 1 本測試」** on a single album first, confirming the folder/album/count inside Apple Photos, then clicking **「🚀 套用全部已確認相簿到照片 App」**.

## Safety Guardrails
- **Never invoke `apply_albums` or `delete` against Apple Photos without explicit user confirmation** (or let the user click the button in the web UI).
- Album creation via `PhotoCleanerHelper.app` is non-destructive and idempotent (safe to re-run without duplicating albums or assets).
- Never commit `data/` or `bin/` to git.
