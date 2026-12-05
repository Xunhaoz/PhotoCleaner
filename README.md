# PhotoCleaner

An agent-in-the-loop macOS toolkit for cleaning up **Apple Photos / iCloud Photos** libraries using **Antigravity + `/swarm`** and a local review web UI — **no external AI API keys required** and **no iCloud original downloads needed**.

PhotoCleaner ships with two reusable Antigravity Workspace Skills:

| Skill | Goal | Output |
|---|---|---|
| [`screenshot-cleanup`](./.agents/skills/screenshot-cleanup/SKILL.md) | Classify all screenshots & screen recordings by **source app** (since iOS strips source-app metadata), browse grouped thumbnails, and batch-delete unwanted ones. | Local web UI (`http://localhost:8765/`) + native PhotoKit deletion |
| [`event-albums`](./.agents/skills/event-albums/SKILL.md) | Ignore existing albums, inspect every photo & video chronologically, synthesize a **minimal, high-signal Folder → Album taxonomy**, curate visually, and write back to Apple Photos. | Local web UI (`http://localhost:8765/events`) + native PhotoKit folder/album writer |

---

## How It Works

```mermaid
flowchart LR
    A["Apple Photos Library<br/>(osxphotos, read-only)"] --> B["Local Previews Only<br/>(zero iCloud downloads)"]
    B --> C["Numbered Contact Sheets<br/>(12-cell or 16-cell grids)"]
    C --> D["Antigravity /swarm<br/>(parallel vision workers)"]
    D --> E["Coordinator QC &<br/>Global Taxonomy Synthesis"]
    E --> F["Local Review Web UI<br/>(localhost:8765)"]
    F --> G["PhotoCleanerHelper.app<br/>(native macOS PhotoKit)"]
```

Why this architecture is fast and accurate:
- **Local previews only**: Reads Apple Photos' cached derivative previews directly — works seamlessly even with *Optimize Mac Storage* enabled.
- **Contact-sheet batching**: Packs 12–16 screenshots or chronological photos (with date + GPS/NoGPS headers) into each image, letting parallel swarm workers classify thousands of items in minutes.
- **Perception separated from taxonomy**: For event albums, workers record faithful per-photo micro-events (`event` / `theme` / `casual` / `utility` / `unclear`), then the coordinator stitches multi-day trips, rescues delayed-save NoGPS photos, filters out noise, and optimizes the *fewest folders × fewest albums × clearest recall* tradeoff.
- **Native PhotoKit bridge**: Deletions trigger macOS's native confirmation dialog and move items to *Recently Deleted* (30-day recovery). Album/folder creation is non-destructive, idempotent, and isolated under an optional root folder.

---

## Requirements

- **macOS 13+** with Apple Photos synced to your iCloud Photo Library
- **Xcode Command Line Tools** (`swiftc`, `codesign`) — install via `xcode-select --install`
- **[uv](https://docs.astral.sh/uv/)** (Python package manager)
- **Antigravity** (for running the `/swarm` agent workflows)

### macOS Permissions (one-time setup)
1. **Full Disk Access**: *System Settings → Privacy & Security → Full Disk Access* → enable **Antigravity** (and Terminal if running scripts manually), then restart the app. Required for `osxphotos` to read `Photos Library.photoslibrary`.
2. **Photos Full Access**: Triggered automatically the first time `PhotoCleanerHelper.app` runs — choose **Full Access** (or enable *PhotoCleaner Helper* under *System Settings → Privacy & Security → Photos*).

---

## Quick Start

```bash
git clone https://github.com/Xunhaoz/PhotoCleaner.git
cd PhotoCleaner

# 1. Install Python dependencies
uv sync

# 2. Build the native macOS PhotoKit helper
chmod +x build_helper.sh
./build_helper.sh
```

### Run via Antigravity Skills (recommended)
Open this folder as your active workspace in Antigravity. The two workspace skills in `.agents/skills/` are discovered automatically:
- Ask Antigravity: *"Clean up my iCloud screenshots by source app"* → activates **`screenshot-cleanup`**.
- Ask Antigravity: *"Organize my photos and videos into minimal event albums"* → activates **`event-albums`**.

### Launch the Local Review Web UI
Once classification or album curation data is generated under `data/`:
```bash
uv run app.py
```
- Screenshot cleanup UI: **http://localhost:8765/**
  - Shift-click range selection, `⌘`-click toggle, `⌘A` select all, `Space` lightbox preview, right-click move app, batch delete via PhotoKit.
- Event albums UI: **http://localhost:8765/events**
  - Approve/skip albums, rename/move/merge folders & albums, filter `📌 跨日撈回` (rescued NoGPS photos), expand `±2 day` nearby unassigned photos, dry-run preview, single-album test write, and full apply.

---

## Project Structure

```text
PhotoCleaner/
├── .agents/skills/
│   ├── screenshot-cleanup/         # Workspace skill for screenshot classification & cleanup
│   │   ├── SKILL.md
│   │   └── references/worker_prompt.md
│   └── event-albums/               # Workspace skill for event perception & album taxonomy
│       ├── SKILL.md
│       └── references/
│           ├── worker_prompt.md
│           └── proposal_spec_schema.md
├── config/
│   └── apps.json                   # Canonical app names for screenshot classification
├── scripts/
│   ├── screenshots/
│   │   ├── 1_inventory.py          # Read screenshots/recordings metadata from Photos
│   │   ├── 2_thumbs.py             # Extract local preview thumbnails
│   │   ├── 3_make_sheets.py        # Build numbered portrait/landscape contact sheets
│   │   ├── 4_validate.py           # Validate worker JSON outputs
│   │   └── 5_merge.py              # Canonicalize & merge -> data/screenshots/labels.json
│   └── events/
│       ├── 1_inventory.py          # Read non-screenshot media (ignoring existing albums)
│       ├── 2_thumbs_sheets.py      # Build thumbnails & chronological 4x4 contact sheets
│       ├── 3_validate.py           # Validate worker event annotations
│       ├── 4_timeline_summary.py   # Merge annotations & build timeline_digest.json
│       └── 5_proposal.py           # Compile declarative proposal_spec.json -> proposal.json
├── static/
│   ├── index.html                  # Screenshot cleanup frontend
│   └── events.html                 # Event album curation frontend
├── app.py                          # FastAPI local web server
├── photokit_helper.swift           # Native macOS PhotoKit delete + folder/album writer
├── build_helper.sh                 # Compiles & ad-hoc signs bin/PhotoCleanerHelper.app
├── pyproject.toml                  # uv project dependencies
└── .gitignore                      # Ignores data/ and bin/ so personal photos stay local
```

---

## Privacy & Safety

- **Personal data never leaves your repo's `.gitignore`**: `data/` (thumbnails, contact sheets, JSON metadata, logs) and `bin/` are gitignored. Never force-add `data/` to git.
- **No silent deletions**: Every delete calls Apple's `PHAssetChangeRequest.deleteAssets`, displays macOS's system confirmation dialog, moves items to *Recently Deleted* (recoverable for 30 days), and logs every UUID locally.
- **Non-destructive album creation**: Creating folders/albums only adds references (zero extra iCloud storage), never touches existing albums, skips assets already in an album (idempotent), and supports wrapping all new folders inside an isolated root folder (e.g., `✨ 活動整理`) for easy review.
