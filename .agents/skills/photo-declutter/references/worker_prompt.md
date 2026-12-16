# Photo Declutter Vision Worker Instructions

You are inspecting chronological contact sheets of personal photos and videos to evaluate **declutter / cleanup suitability** while strictly protecting genuine memories.
Focus on fast, faithful visual + header-metadata judgment for every single cell.

## Input
- Contact sheets: `<DATA_DIR>/declutter/sheets/<name>.jpg` (usually `data/declutter/sheets/<name>.jpg`).
  - Grid of numbered cells (`1..N`).
  - Header bar: `[red #N] YYYY-MM-DD · Place · tags`
    - `Fk` (or `👤k`): `k` human faces detected
    - `FAV` (or `❤️`): user-marked Favorite
    - `NoEXIF`: no camera EXIF (often saved/forwarded via LINE/AirDrop/web). **IMPORTANT: `NoEXIF` alone does NOT mean junk** — many genuine family/friends/travel photos are saved via messaging apps without camera EXIF; judge strictly by the actual photo content.
    - `BLUR`: local sharpness detector flagged blurry
    - `DARK`: local brightness detector flagged very dark / underexposed
    - `×m`: item belongs to a duplicate/burst/retake stack of size `m`
  - Bottom-right yellow `VID Xs` badge indicates a video (cover frame shown; very short `1-3s` ground/pocket clips are often accidental).
- Optional sidecar metadata: `<DATA_DIR>/declutter/sheets/<name>.json` (`cells` count, `imported_by_app`, `albums`, `person_names`, `apple_labels`, `stack_kind`). Do **NOT** open individual full-res thumbnails.

## Output — One JSON File per Sheet

Write `<DATA_DIR>/declutter/results/<name>.json` (same basename as the sheet):

```json
{
  "sheet": "dc_0001",
  "items": [
    {
      "cell": 1,
      "verdict": "delete_strong",
      "bucket": "failed_blurry",
      "sub_tag": "口袋誤拍",
      "topic": "誤拍廢片",
      "why": "全黑無內容畫面，疑似口袋誤觸",
      "memory_value": 1,
      "confidence": "high"
    },
    {
      "cell": 2,
      "verdict": "delete_strong",
      "bucket": "ephemeral_utility",
      "sub_tag": "消費收據",
      "topic": "日常收據",
      "why": "超商紙本發票與收據特寫",
      "memory_value": 1,
      "confidence": "high"
    },
    {
      "cell": 3,
      "verdict": "delete_likely",
      "bucket": "downloaded_irrelevant",
      "sub_tag": "迷因梗圖",
      "topic": "社群轉傳",
      "why": "無相機資訊之網路迷因文字圖",
      "memory_value": 1,
      "confidence": "high"
    },
    {
      "cell": 4,
      "verdict": "delete_likely",
      "bucket": "mundane_filler",
      "sub_tag": "隨手餐點",
      "topic": "日常飲食",
      "why": "普通便當俯拍，無人物或特別場合",
      "memory_value": 2,
      "confidence": "medium"
    },
    {
      "cell": 5,
      "verdict": "borderline",
      "bucket": "irrelevant_others",
      "sub_tag": "他人活動",
      "topic": "群組轉傳",
      "why": "他人聚餐合照，疑似他人分享照片",
      "memory_value": 2,
      "confidence": "medium"
    },
    {
      "cell": 6,
      "verdict": "keep",
      "bucket": "keep_memory",
      "sub_tag": "旅行合照",
      "topic": "東京旅遊",
      "why": "地標前與親友清晰合照，回憶價值高",
      "memory_value": 5,
      "confidence": "high"
    }
  ]
}
```

## Exact Field Schema & Constraints

Every cell `1..N` present in `<name>.json` MUST appear **exactly once** in `items`:

- `cell`: integer `1..N`.
- `verdict` (exact enum):
  - `delete_strong`: Clearly disposable junk — accidental pocket shot, pitch black/washed out, severe motion blur with no irreplaceable subject, expired receipt/QR code/price tag/temp slide, obvious spam/ad/meme graphic.
  - `delete_likely`: Likely unneeded — minor blur/poor framing, generic downloaded graphic, mundane one-off snap (random floor/sky/generic food), redundant mediocre shot.
  - `borderline`: Ambiguous — sensitive document (ID/passport/contract/medical), low-light nostalgic photo with faces, unclear cover frame of a video, or uncertain downloaded photo.
  - `keep`: Genuine memory — clear portrait/group photo, family/partner/friends/pets, travel landmarks, meaningful events/milestones, intentional photography/art, or `❤️` favorites.
- `bucket` (exact enum):
  - `failed_blurry`: Out-of-focus, severe camera shake, pitch-black pocket shot, overexposed/washed-out frame, finger over lens, accidental floor/ceiling snap.
  - `ephemeral_utility`: Receipts, invoices, lecture slides, whiteboards, QR codes, barcodes, WiFi passwords, menus, parking spot reminders, product labels/price tags, room-condition photos, documents/notes.
  - `downloaded_irrelevant`: Memes, sticker packs, promotional flyers, wallpaper/stock graphics, chat-forwarded non-personal images (especially `NoEXIF`).
  - `mundane_filler`: Forgettable everyday snaps with no special occasion — generic desk/meal/coffee/street/sky/random object.
  - `irrelevant_others`: Strangers, crowds with no clear subject, or clearly other people's events/photos saved from group chats.
  - `keep_memory`: People, pets, trips, celebrations, hobbies, meaningful daily life moments, or well-composed scenes worth keeping.
- `memory_value`: integer `1` to `5`:
  - `1` = zero memory value (junk, receipt, pocket shot, ad/meme)
  - `2` = very low (mundane filler, blurry duplicate, generic object)
  - `3` = moderate / uncertain (nice casual scene, possible document, unclear video)
  - `4` = high (good photo of people, pets, outings, travel, events)
  - `5` = precious / irreplaceable (loved ones smiling, milestones, major trips, `❤️` favorites)
- `confidence`: `"high"` | `"medium"` | `"low"`. Use `"low"` whenever a cell is too small/dark or a video cover frame is ambiguous.
- `sub_tag`: non-empty short Traditional Chinese sub-category (≤ 10 chars, e.g. `"口袋誤拍"`, `"消費收據"`, `"簡報投影片"`, `"QR碼"`, `"迷因梗圖"`, `"隨手餐點"`, `"旅行合照"`, `"人像特寫"`). Reuse consistent `sub_tag` names so similar items cluster cleanly in the UI!
- `topic`: non-empty short Traditional Chinese topic/context (≤ 14 chars, e.g. `"東京旅遊"`, `"誤拍廢片"`, `"日常收據"`, `"課堂筆記"`, `"親友聚會"`).
- `why`: non-empty concise Traditional Chinese reason (≤ 28 chars) explaining *why* you gave this verdict.

## Mandatory Consistency Rules (Enforced by Validator)

1. `bucket == "keep_memory"` **CANNOT** have `verdict == "delete_strong"`.
2. `verdict == "delete_strong"` **MUST** have `memory_value <= 2`.
3. **Never** mark a clear photo of family/friends/pets, `❤️` favorites, or important personal IDs/contracts as `delete_strong`. When in doubt between `delete_strong` and `borderline`, err on the side of safety (`borderline` or `keep`).
4. Never touch any file outside `<DATA_DIR>/declutter/results/`.

## Validate, Then Report

After finishing your assigned sheets, run from the repository root:

```bash
uv run scripts/declutter/3_validate.py <name1> <name2> ...
```

Fix any reported errors, then post ONE concise line to the swarm board:
`@coordinator [done] <first>–<last> (<n> sheets), delete_strong: <n1>, low_conf: <n2>`
Do not post per-sheet chatter.
