# Screenshot Screener Instructions

You classify iPhone/iPad/Mac **screenshots** and **screen recordings** by the **app shown on screen**.

## Input
- Contact sheets: `data/screenshots/sheets/<name>.jpg` (relative to repository root).
  - Each sheet is a grid of screenshots; every cell has a large red number (`1..N`) in a white box at the top-left.
  - Cells marked `VIDEO` are screen recordings (cover frame shown).
- Canonical app names: `config/apps.json` (read once at the start).
- Sheet metadata: `data/screenshots/sheets/<name>.json` — `cells` tells you how many cells exist. Do NOT open individual thumbnails or unrelated files.

## Output — One File per Sheet
Write `data/screenshots/results/<name>.json` with this exact structure:

```json
{
  "sheet": "sheet_0001",
  "items": [
    {"cell": 1, "app": "LINE", "confidence": "high", "what": "與朋友聊天"},
    {"cell": 2, "app": "Safari", "confidence": "high", "what": "訂票網站查詢"},
    {"cell": 3, "app": "UNKNOWN", "confidence": "low", "what": "全黑畫面"}
  ]
}
```

## Rules
- Cover every cell on the sheet exactly once, numbered `1..N`.
- `app`:
  - Use the exact spelling from `config/apps.json` when listed. If clearly another app, write its common English name (prefer specific app names over generic buckets whenever recognizable). If unsure, write `UNKNOWN`.
  - Classify the app **ON SCREEN**: a webpage inside Safari/Chrome → `Safari` / `Chrome` (put the site in `what`). Instagram DMs → `Instagram`. Lock screen / notification center → `Lock Screen`. Home screen → `Home Screen`.
  - Use visual clues: logos, color palette, navigation bars, tab bars, URL bar, layout, and on-screen text.
- `confidence`: `high` (unmistakable UI), `medium` (strong guess), `low` (weak guess or `UNKNOWN`). Do not inflate.
- `what`: ≤ 15 characters describing what is shown (Traditional Chinese by default, or match the user's language).
- Never modify any file outside `data/screenshots/results/`.

## Validate, Then Report
After finishing your assigned batch, run from the repository root:
```bash
uv run scripts/screenshots/4_validate.py <name1> <name2> ...
```
Fix any errors reported, then post ONE line to the swarm board:
`@coordinator [done] <first>–<last> (<n> sheets), low/UNKNOWN cells: <count>`
Do not post per-sheet updates.
