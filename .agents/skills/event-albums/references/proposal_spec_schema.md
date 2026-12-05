# Declarative `proposal_spec.json` Schema

Write `data/events/proposal_spec.json` and compile it with:
```bash
uv run scripts/events/5_proposal.py --apply-spec data/events/proposal_spec.json --stats
```

Each photo/video matches **at most one** album (first matching rule in `folders[].albums[]` wins). Items with `kind` in `("utility", "unclear")` are automatically skipped.

## Example

```json
{
  "root_folder": "✨ 活動整理",
  "folders": [
    {
      "id": "f_abroad",
      "name": "✈️ 出國旅遊",
      "albums": [
        {
          "id": "a_tokyo_2025",
          "name": "2025.09 日本東京",
          "approved": true,
          "reason": "東京行程（含跨日撈回的無 GPS 合照）",
          "core_range": ["2025-09-10", "2025-09-18"],
          "match": {
            "date_range": ["2025-09-09", "2025-10-15"],
            "hints_any": ["東京"],
            "countries": ["Japan"],
            "kinds": ["event", "theme", "casual"]
          }
        }
      ]
    },
    {
      "id": "f_career",
      "name": "💻 競賽與研討會",
      "albums": [
        {
          "id": "a_hackathons",
          "name": "黑客松與創新競賽",
          "reason": "歷年黑客松與競賽合輯",
          "match_any": [
            {"hints_any": ["黑客松", "創新大賽", "競賽"]},
            {"scene_any": ["頒獎典禮"], "kinds": ["event"]}
          ]
        }
      ]
    }
  ]
}
```

## Field Reference
- `root_folder` (string): Wrapper folder in Apple Photos; set `""` to create folders directly at top level.
- `core_range` (`[start, end]`, optional): `YYYY-MM-DD` core dates of the event. Any matched `NoGPS` item outside `core_range` is automatically tagged `rescued_nogps` for highlighted review in the web UI.
- `match` (object) or `match_any` (list of objects — matches if any clause matches):
  - `kinds`: allowed `kind` values (default `["event", "theme"]`).
  - `date_range`: `[start_date, end_date]` (`YYYY-MM-DD`, either side may be `null`).
  - `hints_any`: substring match against `event_hint`.
  - `hints_exact`: exact match against `event_hint`.
  - `scene_any`: substring match against `scene`.
  - `countries` / `cities` / `persons`: exact membership match against `media.json` fields.
  - `exclude_hints` / `exclude_uuids` / `include_uuids`: overrides.
  - `require_all` (bool, default `false`): if `true`, all provided positive cues (`hints_*`, `scene_any`, `countries`, `cities`, `persons`) must match; otherwise any one suffices (still constrained by `kinds`, `date_range`, `exclude_*`).
