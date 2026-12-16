---
name: photo-declutter
description: >-
  Declutter and reclaim storage from the user's macOS Apple Photos / iCloud Photo Library
  using pure-PIL duplicate/burst/retake detection, chronological contact sheets, a parallel
  /swarm of vision workers (gemini-4-hydrogen-low), Neon quality-control synthesis, and an
  interactive web UI with Memory Shields, side-by-side best-shot comparison, and safe
  PhotoKit batch deletion. Use this skill when the user wants to clean up blurry, duplicate,
  temporary, downloaded, or large unneeded photos/videos while strictly protecting memories.
---

# Smart Photo Declutter & Storage Slimming

This workflow combines **deterministic local deduplication** (exact duplicates, Apple bursts, and near-duplicate retakes), **bottom-up full-library vision triage** (`/swarm` on `gemini-4-hydrogen-low`), **top-down Neon QC & plan synthesis**, and a **Memory-Shield-first interactive web UI** (`http://localhost:8765/declutter`) so the user can reclaim gigabytes safely without ever risking precious memories.

## Prerequisites & Alignment

1. Ensure `uv sync` and `./build_helper.sh` have been run, and Antigravity has **Full Disk Access** (System Settings → Privacy & Security → Full Disk Access).
2. Check whether `data/events/proposal.json` already exists from `event-albums`:
   - If present, `4_build_plan.py` automatically reuses it to tag event-album photos (auto-protected by the `protect_event_albums` Memory Shield) and avoids redundant thumbnail work (`data/events/thumbs/` is reused automatically).
3. Confirm user preferences (defaults in parentheses if user approves a standard run):
   - **Include screenshots?** *(Default: No — screenshots are handled by `screenshot-cleanup`; pass `--include-screenshots` only if requested.)*
   - **Mode**: Full Vision Triage via `/swarm` *(Default, highest accuracy)* OR Fast Local Heuristic Preview (`--heuristic-only`, zero vision tokens, great for immediate duplicate/blur/video cleanup)?
   - **Vision worker model**: `gemini-4-hydrogen-low` *(Recommended for cost/speed)* or user-specified model.
   - **High-priority shields**: Any specific people, trips/events, or date ranges the user wants highlighted for protection in the UI?

## Stage 0: Inventory, Thumbnails, Avatars, Dedupe & Pilot

Run from repository root (never downloads iCloud originals — uses cached local derivatives only):

```bash
uv run scripts/declutter/1_inventory.py
uv run scripts/declutter/2_thumbs_dedupe.py --thumbs --dedupe --pilot
```

- Report to the user before spending swarm quota:
  - Total active photos/videos and total GB.
  - Detected stacks breakdown (`exact_duplicate`, `burst`, `retake`) and immediately reclaimable MB/GB.
  - Blurry/dark counts, NoEXIF/downloaded counts, and detected named + recurring unnamed people count.
- Visually inspect `data/declutter/sheets/pilot_16a.jpg` and `pilot_16b.jpg` with `read_file` to verify header tags (`👤k`, `❤️`, `NoEXIF`, `BLUR`, `DARK`, `×m`) and image legibility.
- **Fast-preview option**: If the user wants to inspect duplicates/heuristics immediately before running the vision swarm, run `uv run scripts/declutter/4_build_plan.py --heuristic-only --stats` and launch the UI right away.

## Stage 1: Vision Pilot & Full-Library Triage (`/swarm`)

1. **Pilot (1 worker on `gemini-4-hydrogen-low`)**:
   - Spawn `dc-1` (`model: "gemini-4-hydrogen-low"`) with [references/worker_prompt.md](./references/worker_prompt.md) and [references/triage_rules.md](./references/triage_rules.md) rules.
   - Brief it to classify `pilot_16a` and `pilot_16b`, run `uv run scripts/declutter/3_validate.py pilot_16a pilot_16b`, and post `@coordinator [done] ...`.
   - Spot-check worker output against your own reading of `pilot_16a.jpg`. If 16-cell legibility is clear (≥ 90% agreement), proceed with `--per 16`; otherwise drop to `--per 12`.
2. **Build Smart-Skipped Contact Sheets**:
   - Use `--smart-skip` to omit redundant copies of `exact_duplicate` stacks (their annotations are propagated deterministically in Stage 2, saving vision tokens):
   ```bash
   uv run scripts/declutter/2_thumbs_dedupe.py --per 16 --smart-skip
   ```
3. **Dispatch Parallel Workers (`gemini-4-hydrogen-low`)**:
   - Split all `dc_XXXX` sheets evenly across **4–6 workers** (~40–55 sheets per worker to keep context lean).
   - Every worker must follow [references/worker_prompt.md](./references/worker_prompt.md), run `uv run scripts/declutter/3_validate.py <sheet1> ...` on its slice, and post ONE `[done]` line on completion.

## Stage 2: Neon QC, Recheck & Plan Synthesis

1. **Validate all sheets & build initial plan**:
   ```bash
   uv run scripts/declutter/3_validate.py --all
   uv run scripts/declutter/4_build_plan.py --stats --dump-recheck
   ```
2. **Spot-Check & Quality Control (Neon / Coordinator)**:
   - Open at least 2–4 completed sheets (`data/declutter/sheets/dc_XXXX.jpg`) with `read_file` and cross-check against `data/declutter/results/dc_XXXX.json` using [references/triage_rules.md](./references/triage_rules.md):
     - Confirm genuine people/family/travel memories are NEVER marked `delete_strong`.
     - Confirm IDs/passports/contracts/medical records are `borderline`, not `delete_strong`.
     - Confirm blurry/pocket shots and expired receipts/slides are cleanly caught.
3. **Targeted Round-2 Recheck (if `recheck_uuids.json` is non-empty and > 20 items)**:
   ```bash
   uv run scripts/declutter/2_thumbs_dedupe.py --per 4 --prefix recheck --uuids-file data/declutter/recheck_uuids.json
   ```
   - Assign `recheck_XXXX` sheets to remaining worker(s) (or re-inspect directly) at 4-per-sheet high resolution, validate with `uv run scripts/declutter/3_validate.py --all`, and re-run:
   ```bash
   uv run scripts/declutter/4_build_plan.py --stats
   ```
4. Kill all finished vision workers before handing over to the user.

## Stage 3: Interactive Review & Safe PhotoKit Deletion

1. **Launch Web UI**:
   - Ensure `bin/PhotoCleanerHelper.app` exists (`./build_helper.sh`).
   - Start the server as a background daemon: `uv run app.py`.
   - Verify `GET /declutter`, `GET /api/declutter/overview`, `GET /api/declutter/stacks`, and `POST /api/declutter/commit_delete` (`{"dry_run": true}`) return HTTP 200 (**NEVER execute a real delete during verification**).
2. **Guide the User through the Safe 4-Step Flow at `http://localhost:8765/declutter`**:
   - **Step 1 — Configure Memory Shields (`🛡️ 管理回憶護盾`)**: Confirm auto-shields (`❤️ 喜好項目`, `🗂️ 現有相簿`, `✨ 活動相簿`), click circular avatars to shield key people/pets, and shield favorite trips/topics or custom date ranges.
   - **Step 2 — Dedupe Stacks (`👯 重複與連拍精選`)**: Review side-by-side stacks, use `🔍 並排比對` on tricky retakes, or click `✨ 一鍵套用全部自動精選（留最佳1張）` (note: favorites are always hard-shielded, and `allow_dedupe_on_shielded` lets you trim blurry retakes of shielded people while keeping the sharpest shot).
   - **Step 3 — Rescue-Mode High-Confidence Buckets**: Open `📷 失焦與誤拍`, `🧾 過期功能照`, and `📥 下載與轉傳圖` in `🎯 反選保留模式` — click any photo worth saving, then stage the rest into `🧺 待刪暫存箱` in one click. Review `🎬 大檔案與影片` and `🥱 平淡日常雜拍` in `☑️ 點選刪除模式`.
   - **Step 4 — Dry-Run Safety Modal & Single-Item Live Test**: Click `🗑 確認刪除待刪箱` to review the per-bucket breakdown and verify `🛡️ 0 張受保護照片`. Recommend deleting 1 unimportant test photo first so macOS prompts for *PhotoCleaner Helper* Photos access and the user confirms it lands safely in Apple Photos **Recently Deleted (30 days)**.

## Safety Guardrails

- **NEVER delete photos programmatically on the user's behalf.** Deletion is strictly user-initiated via the web UI's Dry-Run Safety Modal and gated by macOS PhotoKit's native confirmation dialog.
- **Memory Shields are enforced server-side AND client-side**: favorites are hard-shielded by default, and turning on a shield automatically rescues matching items out of the trash staging bin.
- **Non-destructive recovery window**: PhotoKit deletion moves assets to Apple Photos' *Recently Deleted* album for 30 days (never permanent immediate wipe).
- **Never commit `data/` or `bin/`** to git.
