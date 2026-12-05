---
name: screenshot-cleanup
description: >-
  Classify all screenshots and screen recordings in the user's macOS Apple Photos / iCloud
  Photo Library by source app using local preview contact sheets and a parallel /swarm of
  vision workers, then launch the interactive web UI for range selection and safe PhotoKit
  batch deletion. Use this skill when the user wants to organize, group, or delete iCloud
  screenshots by app.
---

# Screenshot Cleanup by Source App

Because iOS/macOS screenshots do not store source-app metadata, this workflow renders local preview thumbnails into numbered contact sheets, uses parallel vision workers via `/swarm` to identify each screenshot's source app, performs quality control and targeted re-checks, and serves a local web UI (`http://localhost:8765/`) for Shift-range selection and native PhotoKit deletion.

## Prerequisites

1. Verify environment from the repository root:
   - `uv sync` completed and `bin/PhotoCleanerHelper.app` built (`./build_helper.sh`).
   - Confirm Full Disk Access by running step 1 below; if `osxphotos` raises `Operation not permitted` or `FileNotFoundError`, ask the user to enable **System Settings → Privacy & Security → Full Disk Access** for Antigravity and restart Antigravity.
2. Confirm two quick user preferences before running (skip if already stated):
   - Include screen recordings? (Default: yes; pass `--no-recordings` to step 1 if no.)
   - Worker model for `/swarm`? (Default: `gemini-4-hydrogen-low` if available and user approves; otherwise inherit or follow user choice.)

## Procedure

Run all commands from the repository root. Never download iCloud originals — all scripts use cached local preview derivatives.

### 1. Inventory & Local Previews
```bash
uv run scripts/screenshots/1_inventory.py
uv run scripts/screenshots/2_thumbs.py
uv run scripts/screenshots/3_make_sheets.py --pilot
```
- Report total screenshot/recording count, total size (GB), and `no_local_preview` count to the user before spending swarm quota.
- Inspect `data/screenshots/sheets/pilot_08.jpg` and `pilot_12.jpg` yourself to establish ground truth.

### 2. Pilot Sheet Density (1 Worker)
- Create/title the swarm and spawn 1 worker (`screener-1`) with [references/worker_prompt.md](./references/worker_prompt.md).
- Brief it to classify the pilot sheets (`pilot_04`, `pilot_08`, `pilot_12`), validate with `uv run scripts/screenshots/4_validate.py pilot_04 pilot_08 pilot_12`, and post `@coordinator [done] ...`.
- Compare worker output against your own reading of `pilot_12.jpg`. If accuracy is ≥ 90%, use `--per 12`; otherwise drop to `--per 8`.

### 3. Build Full Contact Sheets & Classify with `/swarm`
```bash
uv run scripts/screenshots/3_make_sheets.py --per 12
```
- Split all `sheet_XXXX` evenly across **4–6 parallel workers** (~40–55 sheets per worker so contexts stay lean). Note which sheet number switches from portrait to landscape in the last worker's brief.
- Each worker must follow [references/worker_prompt.md](./references/worker_prompt.md), run `scripts/screenshots/4_validate.py` on its assigned range, and post one `[done]` line when finished.
- While workers run, spot-check at least 2 completed sheets directly with `read_file` against their JSON results.

### 4. Validate, Merge & Round-2 Re-check
```bash
uv run scripts/screenshots/4_validate.py --all
uv run scripts/screenshots/5_merge.py --check --stats --dump-recheck
```
- Confirm `missing: 0`.
- If `data/screenshots/recheck_uuids.json` is non-empty (low confidence, `UNKNOWN`, or overly generic buckets like `Bank App` / `Securities App` / `Airline App` / `Game`):
  1. Rebuild those items at higher resolution (4 per sheet):
     ```bash
     uv run scripts/screenshots/3_make_sheets.py --per 4 --prefix low --uuids-file data/screenshots/recheck_uuids.json
     ```
  2. Assign `low_XXXX` sheets to remaining workers with explicit instructions to name the **specific** app (e.g., actual bank/airline/game name) instead of generic buckets, and classify borderless cropped content as `Photo` / `PDF/Document` or `UNKNOWN`.
  3. Validate all `low_*` sheets and re-run `uv run scripts/screenshots/5_merge.py --check --stats`.
- Kill all finished screener workers and post `[done]` summary on the swarm board.

### 5. Launch Web UI & Verify
1. Ensure `bin/PhotoCleanerHelper.app` exists (`./build_helper.sh`).
2. Start the server as a background daemon: `uv run app.py`.
3. Verify `GET /api/apps`, `GET /api/photos`, and thumbnail serving return HTTP 200. Optionally verify UI layout & Shift-range selection with a browser subagent (**NEVER click the delete button or press Delete/Backspace during verification**).
4. Hand over `http://localhost:8765/` to the user and instruct them to **test deleting 1 unimportant screenshot first** so macOS prompts for *PhotoCleaner Helper* Photos Full Access and they can verify it lands in *Recently Deleted*.

## Safety Guardrails
- **Never delete photos programmatically on the user's behalf.** Deletion is strictly user-initiated from the web UI and gated by macOS's native PhotoKit confirmation dialog.
- **Never commit `data/` or `bin/`** to version control.
