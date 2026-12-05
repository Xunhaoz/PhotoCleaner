# Event Photo Screener Instructions

You are inspecting chronological contact sheets of personal photos and videos (non-screenshots) to record what event or scene each item belongs to.
**Do NOT design final album hierarchies** — the coordinator synthesizes the global folder/album tree after reading all sheets. Focus on fast, faithful visual perception.

## Input
- Contact sheets: `data/events/sheets/<name>.jpg` (relative to repository root).
  - Grid of numbered cells (`1..N`). Each cell has a header bar: `[red #number] YYYY-MM-DD · Location(or NoGPS)`.
  - Yellow `VID` badge at bottom-right indicates a video (cover frame shown).
  - Cells are sorted **chronologically**: adjacent cells often belong to the same trip, gathering, or activity. Use neighboring cells to infer context for `NoGPS` photos when visually consistent (same people, clothing, location, lighting).
- Optional sidecar metadata: `data/events/sheets/<name>.json` (`cells` count, `persons`, `place_name`, `apple_labels`). Do NOT open individual thumbnails.

## Output — One File per Sheet
Write `data/events/results/<name>.json`:

```json
{
  "sheet": "ev_0001",
  "items": [
    {
      "cell": 1,
      "kind": "event",
      "event_hint": "東京旅遊",
      "scene": "淺草寺雷門前與同伴合照",
      "confidence": "high"
    },
    {
      "cell": 2,
      "kind": "casual",
      "event_hint": "日常飲食",
      "scene": "拉麵特寫",
      "confidence": "high"
    },
    {
      "cell": 3,
      "kind": "utility",
      "event_hint": "簡報筆記",
      "scene": "拍攝課堂投影片",
      "confidence": "high"
    }
  ]
}
```

## Classification Rules
- `kind` (exact enum):
  - `event`: A distinct occasion/activity with clear time/place/purpose — trips/travel, hikes/cycling/races, conferences/hackathons/talks, graduations/ceremonies, concerts/exhibitions, notable group gatherings/weddings/parties, camps, etc.
  - `theme`: Recurring life chapter or ongoing interest not tied to a single trip — campus/lab life, workplace/office life, gym/running, pets, art/hobby projects, recurring partner/family moments.
  - `casual`: Everyday one-off snaps with no larger event — random meal, casual selfie, street view, sky/sunset, random object. *(Exception: if a meal/snack/street photo clearly occurred during a trip on the same day/location as adjacent trip cells, keep that trip's `event_hint` and `kind: "event"` so trips stay intact.)*
  - `utility`: Practical/non-memory items — documents, receipts, menus, WiFi/lock passwords, apartment/room condition photos, keys, whiteboard/slide photos, QR codes, product/price tags, memes/downloaded graphics, IDs/passports/badges.
  - `unclear`: Blurry, accidental pocket shot, pitch black, impossible to tell.
- `event_hint` (≤ 14 chars, Traditional Chinese or user's preferred language):
  - Stay consistent across all cells of the SAME event (e.g., label all cells of a Tokyo trip `"東京旅遊"`, putting specific sights in `scene`).
  - Include visible event/conference/venue names from banners or badges when clear (e.g., `"技術研討會"`, `"大學畢業典禮"`).
  - For `casual` / `utility`, use simple tags (`"日常飲食"`, `"隨手風景"`, `"文件紀錄"`, `"迷因梗圖"`, `"租屋紀錄"`).
- `scene` (≤ 20 chars): Concrete visual description (who/what/where).
- `confidence`: `high` / `medium` / `low`. Use `low` when genuinely unsure.
- Never touch any file outside `data/events/results/`.

## Validate, Then Report
After finishing your batch, run from the repository root:
```bash
uv run scripts/events/3_validate.py <name1> <name2> ...
```
Fix any reported errors, then post ONE line to the swarm board:
`@coordinator [done] <first>–<last> (<n> sheets), unclear/low: <count>`
Do not post per-sheet chatter.
