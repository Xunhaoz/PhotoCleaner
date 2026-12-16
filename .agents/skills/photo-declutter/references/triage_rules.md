# Photo Declutter Triage Rules & Calibration Guide

This reference defines the shared classification principles for vision workers, Neon QC spot-checks, and plan synthesis (`4_build_plan.py`).

## Core Safety Principle: Zero Regret First

Reclaiming storage is only useful if the user **trusts** the tool not to touch irreplaceable memories.
- **High precision on `delete_strong`**: Only items that almost any human would immediately discard.
- **Conservative on faces, pets, trips, and legal/personal documents**: If uncertain, downgrade to `borderline` (`memory_value: 3`, `confidence: "low"`) so it enters human review or Round-2 4-per-sheet recheck rather than a Rescue-Mode auto-trash bucket.
- **Memory Shields override triage**: Even if an item scores high for deletion, backend & UI shields (`favorite`, `albums`, `event_album`, protected people/topics/dates/keywords) block non-stack deletion automatically.

## The 8 Triage Buckets

| Bucket ID | Label | UI Default Mode | What Belongs Here |
| --- | --- | --- | --- |
| `failed_blurry` | 📷 失焦與誤拍 | **Rescue (`rescue`)** | Pocket shots, pitch-black frames, blown-out white frames, severe motion blur, finger blocking lens, accidental floor/shoe/ceiling snaps. |
| `ephemeral_utility` | 🧾 過期功能照 | **Rescue (`rescue`)** | Paper receipts, invoices, delivery labels, lecture slides, whiteboards, QR codes, barcodes, WiFi/door codes, menus, price tags, parking-bay reminders, temporary notes. |
| `downloaded_irrelevant` | 📥 下載與轉傳圖 | **Rescue (`rescue`)** | Memes, reaction images, chat-forwarded ads/flyers/infographics, generic wallpapers, stock images (`NoEXIF` + LINE/WeChat/Safari/etc.). |
| `mundane_filler` | 🥱 平淡日常雜拍 | **Pick (`pick`)** | Unremarkable everyday snaps (routine lunch, empty desk, random curb/sky, repetitive angles) with no event/person significance. |
| `irrelevant_others` | 👥 無關他人照片 | **Pick (`pick`)** | Accidental crowd/stranger shots, or forwarded photos of people/events unrelated to the user. |
| `space_hogs_videos` | 🎬 大檔案與影片 | **Pick (`pick`)** | All active videos in the sidebar queue (and large ≥30MB / accidental ≤3s non-memory videos in `triage.json`). |
| `borderline_review` | 🤔 邊緣待確認 | **Pick (`pick`)** | Low-confidence items, ambiguous video cover frames, potentially important documents, or mixed signals needing a quick human glance. |
| `keep_memory` | 💎 珍貴回憶 | **Pick (`pick`)** | Family, partner, friends, pets, travel, milestones, celebrations, hobbies, well-composed photography, and favorites. |

> Vision workers emit the 6 semantic buckets (`failed_blurry`, `ephemeral_utility`, `downloaded_irrelevant`, `mundane_filler`, `irrelevant_others`, `keep_memory`). `4_build_plan.py` routes low-confidence borderline items to `borderline_review` and large/short non-memory videos to `space_hogs_videos`.

## Subtle Edge Cases & Calibration Rules

1. **Important Documents vs. Ephemeral Utility**
   - *Ephemeral (`delete_strong` / `delete_likely`)*: supermarket receipt, restaurant menu, conference QR code, blackboard notes, WiFi password sticker, product shelf tag.
   - *Sensitive / Potentially Important (`borderline`, `memory_value: 3`)*: passports, national IDs, driver's licenses, signed contracts, medical reports, tax forms, bank cards, insurance policies. **Never** mark these `delete_strong`.
2. **Blurry Photos with People (`👤k`)**
   - If a photo is slightly soft/low-light but shows loved ones smiling or a rare event (concert, birthday, candlelit dinner), classify as `keep_memory` or `borderline` — NOT `failed_blurry` + `delete_strong`.
   - Only classify a face photo as `failed_blurry` when it is unrecognizably blurred/shaken OR clearly a failed retake inside a `×m` stack where sharper frames exist.
3. **Trip Meals & Travel Street Snaps**
   - A routine office lunch -> `mundane_filler` (`delete_likely`, `memory_value: 2`).
   - A memorable meal or street view during an overseas trip (notice foreign `Place` or adjacent trip cells on the chronological contact sheet) -> `keep_memory` (`keep`, `memory_value: 4`) or `borderline` (`memory_value: 3`).
4. **NoEXIF Photos (`NoEXIF` header tag)**
   - Many genuine memories shared by friends via AirDrop/LINE/WeChat lack camera EXIF!
   - Use visual content first: a group photo with friends sent via LINE is `keep_memory` (even with `NoEXIF`), whereas a meme, product screenshot, or ad graphic with `NoEXIF` is `downloaded_irrelevant`.
5. **Stacks (`×m` header tag) & `allow_dedupe_on_shielded`**
   - Exact duplicate losers are skipped during vision annotation (`--smart-skip`) and inherit their representative's annotation (`source: "propagated:<rep_uuid>"`).
   - Burst and retake stacks keep all members visible so workers can flag obviously bad frames (`failed_blurry` / `mundane_filler`) while `2_thumbs_dedupe.py` picks the highest-quality best shot automatically.
6. **Videos (`VID Xs`)**
   - Contact sheets only show one cover frame. Do NOT assume a video is junk unless the cover frame is obviously pocket-black/floor AND duration is very short (e.g., `VID 1s`–`2s`). Otherwise use `borderline` or `keep` with `confidence: "low"` / `"medium"`.

## Neon QC Spot-Check Checklist

Before finalizing `data/declutter/triage.json`, the coordinator / Neon verifier should spot-check 2–4 sheets across different years and verify:
- Zero `delete_strong` false positives on clear human portraits, pets, or travel memories.
- Zero `delete_strong` on IDs/passports/contracts.
- Consistent Traditional Chinese `sub_tag` names (so UI sub-tag filter chips group cleanly instead of fragmenting into 50 synonyms).
- Low-confidence & borderline items dumped via `--dump-recheck` and re-evaluated at `--per 4` when > 20 items need a closer look.
