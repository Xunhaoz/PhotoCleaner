"""Generate thumbnails, face avatars, pure-PIL visual metrics, duplicate/burst/retake stacks,
and declutter contact sheets.

Usage:
  uv run scripts/declutter/2_thumbs_dedupe.py --thumbs --dedupe --pilot
  uv run scripts/declutter/2_thumbs_dedupe.py --thumbs --dedupe --per 16 --smart-skip
  uv run scripts/declutter/2_thumbs_dedupe.py --per 4 --prefix recheck --uuids-file data/declutter/recheck_uuids.json
"""
import argparse
import json
import math
import os
import shutil
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("PHOTOCLEANER_DATA_DIR", str(ROOT / "data")))
DC = DATA_DIR / "declutter"
EV = DATA_DIR / "events"
THUMBS = DC / "thumbs"
THUMBS_S = THUMBS / "s"
AVATARS = DC / "avatars"
SHEETS = DC / "sheets"

FONT_CANDIDATES = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def get_font(size):
    for fp in FONT_CANDIDATES:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def best_src(item):
    cands = list(item.get("derivatives") or [])
    orig = item.get("original_local")
    if orig and (not item.get("is_video") or not cands):
        cands.append(orig)
    best, area = None, -1
    for p in cands:
        if not p or not os.path.exists(p):
            continue
        try:
            with Image.open(p) as im:
                a = im.size[0] * im.size[1]
            if a > area:
                best, area = p, a
        except Exception:
            pass
    return best


def make_thumb(item):
    u = item["uuid"]
    big = THUMBS / f"{u}.jpg"
    small = THUMBS_S / f"{u}.jpg"
    if big.exists() and small.exists():
        return None

    ev_big = EV / "thumbs" / f"{u}.jpg"
    ev_small = EV / "thumbs" / "s" / f"{u}.jpg"
    if ev_big.exists():
        try:
            if not big.exists():
                shutil.copy2(ev_big, big)
            if not small.exists():
                if ev_small.exists():
                    shutil.copy2(ev_small, small)
                else:
                    with Image.open(big) as im:
                        c = im.convert("RGB")
                        c.thumbnail((400, 400), Image.LANCZOS)
                        c.save(small, "JPEG", quality=80)
            return None
        except Exception:
            pass

    src = best_src(item)
    if not src:
        return u
    try:
        with Image.open(src) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
        for path, side, q in ((big, 1200, 84), (small, 400, 80)):
            if not path.exists():
                c = im.copy()
                c.thumbnail((side, side), Image.LANCZOS)
                c.save(path, "JPEG", quality=q)
        return None
    except Exception as e:
        return f"{u}:{e}"


def make_avatar(person, media_map):
    puuid = person.get("person_uuid")
    if not puuid:
        return None
    out = AVATARS / f"{puuid}.jpg"
    if out.exists():
        return None
    ku = person.get("key_photo_uuid")
    src = None
    if ku:
        for cand in (THUMBS / f"{ku}.jpg", EV / "thumbs" / f"{ku}.jpg", THUMBS_S / f"{ku}.jpg"):
            if cand.exists():
                src = cand
                break
        if src is None and ku in media_map:
            b = best_src(media_map[ku])
            if b:
                src = Path(b)
    if src is None:
        return puuid
    try:
        with Image.open(src) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
        w, h = im.size
        box = person.get("key_face_box") or {}
        cx = box.get("cx")
        cy = box.get("cy")
        fsize = box.get("size")
        if (
            isinstance(cx, (int, float))
            and isinstance(cy, (int, float))
            and isinstance(fsize, (int, float))
            and fsize > 0
            and 0.0 <= cx <= 1.0
            and 0.0 <= cy <= 1.0
        ):
            # Apple Photos centery is bottom-up (0 at bottom, 1 at top)
            px = cx * w
            py = (1.0 - cy) * h
            min_dim = min(w, h)
            side = fsize * max(w, h) * 2.0
            side = max(min_dim * 0.15, min(float(min_dim), side))
            side_i = max(1, int(round(side)))
            x0 = int(round(px - side_i / 2.0))
            y0 = int(round(py - side_i / 2.0))
            x0 = max(0, min(w - side_i, x0))
            y0 = max(0, min(h - side_i, y0))
            crop = im.crop((x0, y0, x0 + side_i, y0 + side_i)).resize((160, 160), Image.LANCZOS)
        else:
            crop = ImageOps.fit(im, (160, 160), Image.LANCZOS)
        crop.save(out, "JPEG", quality=85)
        return None
    except Exception as e:
        return f"{puuid}:{e}"


def compute_metrics_one(item):
    u = item["uuid"]
    src = None
    for cand in (THUMBS_S / f"{u}.jpg", THUMBS / f"{u}.jpg", EV / "thumbs" / "s" / f"{u}.jpg"):
        if cand.exists():
            src = cand
            break
    if src is None:
        return u, None
    try:
        with Image.open(src) as raw:
            im = raw.convert("RGB")

        # 64-bit dhash from 9x8 gray
        g_d = im.convert("L").resize((9, 8), Image.LANCZOS)
        px_d = g_d.tobytes()
        dval = 0
        for row in range(8):
            base = row * 9
            for col in range(8):
                dval = (dval << 1) | (1 if px_d[base + col] > px_d[base + col + 1] else 0)
        dhash = f"{dval:016x}"

        # 64-bit ahash from 8x8 gray
        g_a = im.convert("L").resize((8, 8), Image.LANCZOS)
        px_a = g_a.tobytes()
        avg_a = sum(px_a) / 64.0
        aval = 0
        for v in px_a:
            aval = (aval << 1) | (1 if v >= avg_a else 0)
        ahash = f"{aval:016x}"

        # 48-bin L2-normalized RGB hist from 64x64
        small64 = im.resize((64, 64), Image.BILINEAR)
        raw_h = small64.histogram()  # 768 bins (256 R, 256 G, 256 B)
        bins = []
        for ch in range(3):
            off = ch * 256
            for b in range(16):
                bins.append(sum(raw_h[off + b * 16 : off + (b + 1) * 16]))
        norm = math.sqrt(sum(v * v for v in bins))
        hist = [round(v / norm, 5) for v in bins] if norm > 0 else [0.0] * 48

        # Sharpness & brightness on max-320px gray
        g320 = im.convert("L")
        g320.thumbnail((320, 320), Image.BILINEAR)
        st_b = ImageStat.Stat(g320)
        b_mean = round(float(st_b.mean[0]), 2)
        b_std = round(float(st_b.stddev[0]), 2)

        edges = g320.filter(ImageFilter.FIND_EDGES)
        ew, eh = edges.size
        if ew > 6 and eh > 6:
            edges = edges.crop((2, 2, ew - 2, eh - 2))
        sharpness = round(float(ImageStat.Stat(edges).stddev[0]), 2)

        is_dark = bool(b_mean < 18.0 and b_std < 14.0)
        is_washed = bool(b_mean > 242.0 and b_std < 12.0)
        is_blurry = bool(sharpness < 7.0 and not is_dark and not is_washed)

        return u, {
            "dhash": dhash,
            "ahash": ahash,
            "hist": hist,
            "sharpness": sharpness,
            "brightness_mean": b_mean,
            "brightness_std": b_std,
            "is_dark": is_dark,
            "is_washed": is_washed,
            "is_blurry": is_blurry,
        }
    except Exception:
        return u, None


def dhash_dist(h1, h2):
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def hist_sim(v1, v2):
    return sum(a * b for a, b in zip(v1, v2))


def parse_ts(iso_str):
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


class _UnionFind:
    def __init__(self, keys):
        self.parent = {k: k for k in keys}

    def find(self, x):
        p = self.parent[x]
        while p != self.parent[p]:
            self.parent[p] = self.parent[self.parent[p]]
            p = self.parent[p]
        self.parent[x] = p
        return p

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def _has_open_eyes(faces_meta):
    for f in faces_meta or []:
        if f.get("is_pet"):
            continue
        es = f.get("eye_state")
        if es == 2 or (isinstance(es, str) and es.lower() in ("open", "both_open", "2")):
            return True
    return False


def _has_smile(faces_meta):
    for f in faces_meta or []:
        if f.get("is_pet"):
            continue
        if f.get("has_smile"):
            return True
    return False


def _member_quality(item, vm, max_sharpness, max_area):
    sc = item.get("apple_scores") or {}
    sharp = float(vm.get("sharpness", 0.0)) if vm else 0.0
    if sc and "overall" in sc:
        raw_apple = (
            35.0 * float(sc.get("overall", 0.5))
            + 15.0 * float(sc.get("curation", 0.5))
            + 15.0 * float(sc.get("sharply_focused", 0.5))
            - 35.0 * abs(float(sc.get("failure", 0.0)))
            - 10.0 * abs(float(sc.get("noise", 0.0)))
        )
        base = max(0.0, min(65.0, raw_apple))
        if max_sharpness > 0:
            base += 10.0 * (sharp / max_sharpness)
    else:
        rel_sharp = 40.0 * (sharp / max_sharpness) if max_sharpness > 0 else 20.0
        b_mean = float(vm.get("brightness_mean", 128.0)) if vm else 128.0
        b_std = float(vm.get("brightness_std", 40.0)) if vm else 40.0
        exp_bonus = max(0.0, 15.0 * (1.0 - abs(b_mean - 128.0) / 128.0))
        if b_std < 18.0:
            exp_bonus *= 0.5
        base = rel_sharp + exp_bonus

    score = base
    if item.get("favorite"):
        score += 30.0
    if item.get("has_adjustments"):
        score += 15.0
    if item.get("burst_selected"):
        score += 12.0
    if item.get("albums"):
        score += 8.0

    area = (item.get("width") or 0) * (item.get("height") or 0)
    if max_area > 0 and area > 0:
        score += 8.0 * (area / max_area)

    faces = item.get("faces_meta") or []
    if _has_smile(faces):
        score += 5.0
    if _has_open_eyes(faces):
        score += 5.0

    if vm and (vm.get("is_dark") or vm.get("is_blurry") or vm.get("is_washed")):
        score -= 20.0

    return round(max(0.0, min(100.0, score)), 1)


def _aspect_ratio(item):
    w = item.get("width") or 0
    h = item.get("height") or 0
    if w > 0 and h > 0:
        return w / h
    return 1.0


def build_stacks(items, metrics, window_sec=180):
    media_map = {it["uuid"]: it for it in items}
    used = set()
    raw_groups = []  # list of (kind, list_of_uuids)

    # 1. Exact duplicates across ALL dates
    uf_exact = _UnionFind(media_map.keys())
    for it in items:
        u = it["uuid"]
        for dup_u in it.get("apple_duplicates") or []:
            if dup_u in media_map and dup_u != u:
                uf_exact.union(u, dup_u)

    by_hash = defaultdict(list)
    for u, vm in metrics.items():
        if vm.get("brightness_std", 0.0) > 12.0:
            by_hash[(vm["dhash"], vm["ahash"])].append(u)

    for bucket_uuids in by_hash.values():
        if len(bucket_uuids) < 2:
            continue
        for i in range(len(bucket_uuids)):
            u1 = bucket_uuids[i]
            m1 = metrics[u1]
            r1 = _aspect_ratio(media_map[u1])
            for j in range(i + 1, len(bucket_uuids)):
                u2 = bucket_uuids[j]
                m2 = metrics[u2]
                r2 = _aspect_ratio(media_map[u2])
                if abs(r1 - r2) < 0.05 and hist_sim(m1["hist"], m2["hist"]) >= 0.985:
                    uf_exact.union(u1, u2)

    # Fast 4x16-bit multi-index global near-duplicate pass (finds all dhash_dist <= 3 across all dates)
    chunk_buckets = defaultdict(list)
    for u, vm in metrics.items():
        if vm.get("brightness_std", 0.0) <= 12.0:
            continue
        dh_int = int(vm["dhash"], 16)
        if dh_int.bit_count() < 6:
            continue
        for b in range(4):
            chunk_val = (dh_int >> (b * 16)) & 0xFFFF
            chunk_buckets[(b, chunk_val)].append(u)

    seen_near_pairs = set()
    for bucket_uuids in chunk_buckets.values():
        if len(bucket_uuids) < 2 or len(bucket_uuids) > 200:
            continue
        for i in range(len(bucket_uuids)):
            u1 = bucket_uuids[i]
            m1 = metrics[u1]
            r1 = _aspect_ratio(media_map[u1])
            for j in range(i + 1, len(bucket_uuids)):
                u2 = bucket_uuids[j]
                pair = (u1, u2) if u1 < u2 else (u2, u1)
                if pair in seen_near_pairs:
                    continue
                seen_near_pairs.add(pair)
                if uf_exact.find(u1) == uf_exact.find(u2):
                    continue
                m2 = metrics[u2]
                r2 = _aspect_ratio(media_map[u2])
                s1 = float(m1.get("sharpness", 0.0))
                s2 = float(m2.get("sharpness", 0.0))
                sharp_ratio = (min(s1, s2) / max(s1, s2)) if max(s1, s2) > 0 else 1.0
                if (
                    abs(r1 - r2) < 0.05
                    and dhash_dist(m1["dhash"], m2["dhash"]) <= 1
                    and dhash_dist(m1["ahash"], m2["ahash"]) <= 1
                    and hist_sim(m1["hist"], m2["hist"]) >= 0.992
                    and sharp_ratio >= 0.80
                ):
                    uf_exact.union(u1, u2)

    exact_comps = defaultdict(list)
    for u in media_map:
        exact_comps[uf_exact.find(u)].append(u)
    for comp in exact_comps.values():
        if len(comp) >= 2:
            raw_groups.append(("exact_duplicate", comp))
            used.update(comp)

    # 2. Apple Burst groups
    by_burst = defaultdict(list)
    for it in items:
        u = it["uuid"]
        if u in used:
            continue
        bg = it.get("burst_uuid_group")
        if bg:
            by_burst[bg].append(u)
    for comp in by_burst.values():
        if len(comp) >= 2:
            raw_groups.append(("burst", comp))
            used.update(comp)

    # 3. Near-duplicate Retake stacks (chronological sliding window, photos only)
    photo_seq = []
    for it in items:
        u = it["uuid"]
        if u in used or it.get("is_video"):
            continue
        ts = parse_ts(it.get("taken_at"))
        if ts is None or u not in metrics:
            continue
        photo_seq.append((ts, u))
    photo_seq.sort(key=lambda x: (x[0], x[1]))

    clusters = []  # list of {"anchor": u, "members": [u, ...]}
    u_to_cluster = {}

    for idx, (ts, u) in enumerate(photo_seq):
        vm = metrics[u]
        it = media_map[u]
        orient_u = (it.get("width") or 0) >= (it.get("height") or 0)

        best_cid = None
        best_dist = 999
        start_j = max(0, idx - 64)
        for j in range(idx - 1, start_j - 1, -1):
            prev_ts, prev_u = photo_seq[j]
            dt = ts - prev_ts
            if dt > window_sec:
                break
            prev_vm = metrics[prev_u]
            prev_it = media_map[prev_u]
            # Guard against merging featureless flat/dark frames as retakes
            if vm.get("brightness_std", 0.0) <= 12.0 and prev_vm.get("brightness_std", 0.0) <= 12.0:
                continue

            dd = dhash_dist(vm["dhash"], prev_vm["dhash"])
            ad = dhash_dist(vm["ahash"], prev_vm["ahash"])
            hs = hist_sim(vm["hist"], prev_vm["hist"])
            same_orient = orient_u == ((prev_it.get("width") or 0) >= (prev_it.get("height") or 0))
            both_structured = (
                int(vm["dhash"], 16).bit_count() >= 6 and int(prev_vm["dhash"], 16).bit_count() >= 6
            )

            matched = (
                (dd <= 8 and hs >= 0.90)
                or (dt <= 30.0 and dd <= 12 and hs >= 0.92 and same_orient)
                or (dt <= 30.0 and dd <= 8 and same_orient and both_structured)
                or (dt <= 60.0 and ad <= 12 and hs >= 0.965 and same_orient)
            )
            if not matched:
                continue

            cid = u_to_cluster.get(prev_u)
            if cid is None:
                # prev_u has no cluster yet; anchor would be prev_u
                anchor_u = prev_u
                anchor_vm = metrics[anchor_u]
                if min(dhash_dist(vm["dhash"], anchor_vm["dhash"]), dhash_dist(vm["ahash"], anchor_vm["ahash"])) <= 14:
                    if dd < best_dist:
                        best_dist = dd
                        best_cid = ("new", prev_u)
            else:
                anchor_u = clusters[cid]["anchor"]
                anchor_vm = metrics[anchor_u]
                if min(dhash_dist(vm["dhash"], anchor_vm["dhash"]), dhash_dist(vm["ahash"], anchor_vm["ahash"])) <= 14:
                    if dd < best_dist:
                        best_dist = dd
                        best_cid = ("existing", cid)

        if best_cid is not None:
            mode, ref = best_cid
            if mode == "new":
                cid = len(clusters)
                clusters.append({"anchor": ref, "members": [ref, u]})
                u_to_cluster[ref] = cid
                u_to_cluster[u] = cid
            else:
                clusters[ref]["members"].append(u)
                u_to_cluster[u] = ref

    for cl in clusters:
        if len(cl["members"]) >= 2:
            raw_groups.append(("retake", cl["members"]))
            used.update(cl["members"])

    # Score & finalize stacks
    stacks = []
    for kind, member_uuids in raw_groups:
        s_items = [media_map[u] for u in member_uuids]
        max_sharp = max((metrics.get(u, {}).get("sharpness", 0.0) for u in member_uuids), default=0.0)
        max_area = max(((m.get("width") or 0) * (m.get("height") or 0) for m in s_items), default=0)

        scored = []
        for m in s_items:
            u = m["uuid"]
            vm = metrics.get(u)
            q = _member_quality(m, vm, max_sharp, max_area)
            scored.append((q, m, vm))

        # Deterministic best tie-break: higher quality_score, favorite, burst_selected,
        # has_exif_camera, larger size_bytes, earlier taken_at, smaller uuid
        scored.sort(
            key=lambda t: (
                -t[0],
                not bool(t[1].get("favorite")),
                not bool(t[1].get("burst_selected")),
                not bool(t[1].get("has_exif_camera")),
                -(t[1].get("size_bytes") or 0),
                t[1].get("taken_at") or "9999",
                t[1]["uuid"],
            )
        )

        best_q, best_m, best_vm = scored[0]
        best_u = best_m["uuid"]
        best_sharp = float(best_vm.get("sharpness", 0.0)) if best_vm else 0.0
        best_area = (best_m.get("width") or 0) * (best_m.get("height") or 0)
        best_size = best_m.get("size_bytes") or 0
        best_overall = (best_m.get("apple_scores") or {}).get("overall")

        members_out = []
        for idx_m, (q, m, vm) in enumerate(scored):
            u = m["uuid"]
            is_best = idx_m == 0
            m_sharp = float(vm.get("sharpness", 0.0)) if vm else 0.0
            if is_best:
                dd = 0
                hs = 1.0
                reasons = []
            else:
                if best_vm and vm:
                    dd = dhash_dist(best_vm["dhash"], vm["dhash"])
                    hs = round(hist_sim(best_vm["hist"], vm["hist"]), 4)
                else:
                    dd = 0
                    hs = 0.0
                reasons = []
                if kind == "exact_duplicate":
                    reasons.append("重複存檔")
                if vm and (vm.get("is_blurry") or (best_sharp > 0 and m_sharp < best_sharp * 0.85)):
                    reasons.append("較模糊")
                m_overall = (m.get("apple_scores") or {}).get("overall")
                if best_overall is not None and m_overall is not None and m_overall < best_overall - 0.05:
                    reasons.append("Apple品質分較低")
                m_area = (m.get("width") or 0) * (m.get("height") or 0)
                if best_area > 0 and m_area > 0 and m_area < best_area * 0.95:
                    reasons.append("解析度較小")
                m_size = m.get("size_bytes") or 0
                if best_size > 0 and m_size > 0 and m_size < best_size * 0.90:
                    reasons.append("檔案較小")
                if kind == "burst" and best_m.get("burst_selected") and not m.get("burst_selected"):
                    reasons.append("非連拍精選")
                if not reasons:
                    reasons.append("綜合評分較低")

            members_out.append({
                "uuid": u,
                "is_best": is_best,
                "quality_score": q,
                "dhash_dist": dd,
                "hist_sim": hs,
                "sharpness": round(m_sharp, 2),
                "diff_reasons": reasons,
            })

        total_bytes = sum(int(m.get("size_bytes") or 0) for m in s_items)
        reclaimable = max(0, total_bytes - int(best_size))
        dates = [m["taken_at"] for m in s_items if m.get("taken_at")]
        taken_at = min(dates) if dates else None

        stacks.append({
            "stack_id": "",
            "kind": kind,
            "taken_at": taken_at,
            "count": len(members_out),
            "recommended_keep_uuid": best_u,
            "total_bytes": total_bytes,
            "reclaimable_bytes": reclaimable,
            "members": members_out,
        })

    stacks.sort(
        key=lambda s: (
            -s["reclaimable_bytes"],
            -s["count"],
            s["taken_at"] or "",
            s["recommended_keep_uuid"],
        )
    )
    for idx, st in enumerate(stacks, 1):
        st["stack_id"] = f"st_{idx:04d}"

    return stacks


def infer_home_country(items):
    c = Counter(it["country"] for it in items if it.get("country"))
    return c.most_common(1)[0][0] if c else None


def short_place(it, home_country):
    if it.get("city") and it.get("country") and it["country"] != home_country:
        return f"{it['country'][:8]}/{it['city'][:10]}"
    if it.get("city"):
        return it["city"][:12]
    if it.get("country"):
        return it["country"][:12]
    return "NoGPS"


def build_cell_tags(it, vm, st_info):
    tags = []
    fc = it.get("face_count") or 0
    if fc > 0:
        tags.append(f"F{fc}")
    if it.get("favorite"):
        tags.append("FAV")
    if not it.get("has_exif_camera", True):
        tags.append("NoEXIF")
    if vm:
        if vm.get("is_blurry"):
            tags.append("BLUR")
        if vm.get("is_dark"):
            tags.append("DARK")
    if st_info and st_info["count"] >= 2:
        tags.append(f"×{st_info['count']}")
    return tags


def render_sheet(items, per, name, home_country, metrics, stack_by_uuid):
    if per == 4:
        cols, cw, ch, bar = 2, 620, 620, 44
    elif per == 12:
        cols, cw, ch, bar = 4, 420, 420, 38
    else:  # 16
        cols, cw, ch, bar = 4, 400, 400, 38
    rows = -(-per // cols)
    gap = 8
    cell_h = ch + bar
    W = cols * cw + (cols + 1) * gap
    H = rows * cell_h + (rows + 1) * gap

    sheet = Image.new("RGB", (W, H), (28, 28, 30))
    draw = ImageDraw.Draw(sheet)
    f_num = get_font(22 if per >= 12 else 28)
    f_meta = get_font(14 if per >= 12 else 20)
    f_vid = get_font(18 if per >= 12 else 24)

    cells_meta = {}
    for i, it in enumerate(items):
        r, c = divmod(i, cols)
        x0 = gap + c * (cw + gap)
        y0 = gap + r * (cell_h + gap)
        n = str(i + 1)
        u = it["uuid"]
        vm = metrics.get(u)
        st_info = stack_by_uuid.get(u)

        draw.rectangle([x0, y0, x0 + cw, y0 + bar], fill=(18, 18, 20))
        nw = 40 if len(n) == 1 else 52
        draw.rectangle([x0, y0, x0 + nw, y0 + bar], fill=(235, 64, 52))
        draw.text((x0 + 9, y0 + 5), n, fill="white", font=f_num)

        dt = (it.get("taken_at") or "????-??-??")[:10]
        pl = short_place(it, home_country)
        tags = build_cell_tags(it, vm, st_info)
        header = f"{dt} · {pl}"
        if tags:
            header = f"{header} · {' '.join(tags)}"
        draw.text((x0 + nw + 6, y0 + 9), header[:44], fill=(235, 235, 240), font=f_meta)

        ix0, iy0 = x0, y0 + bar
        draw.rectangle([ix0, iy0, ix0 + cw, iy0 + ch], fill=(44, 44, 48))
        tp = THUMBS / f"{u}.jpg"
        if not tp.exists():
            tp = EV / "thumbs" / f"{u}.jpg"
        if tp.exists():
            try:
                with Image.open(tp) as im:
                    im = im.convert("RGB")
                    im.thumbnail((cw, ch), Image.LANCZOS)
                    sheet.paste(im, (ix0 + (cw - im.width) // 2, iy0 + (ch - im.height) // 2))
            except Exception:
                pass

        if it.get("is_video"):
            dur = f" {int(round(it['duration']))}s" if it.get("duration") is not None else ""
            vw = 105 if dur else 75
            draw.rectangle([ix0 + cw - vw, iy0 + ch - 30, ix0 + cw, iy0 + ch], fill=(0, 0, 0))
            draw.text((ix0 + cw - vw + 6, iy0 + ch - 27), f"VID{dur}", fill=(255, 214, 10), font=f_vid)

        cells_meta[n] = {
            "uuid": u,
            "taken_at": it.get("taken_at"),
            "country": it.get("country"),
            "city": it.get("city"),
            "place_name": it.get("place_name"),
            "is_video": bool(it.get("is_video")),
            "duration": it.get("duration"),
            "size_bytes": it.get("size_bytes", 0),
            "has_exif_camera": it.get("has_exif_camera", True),
            "imported_by_app": it.get("imported_by_app"),
            "favorite": bool(it.get("favorite")),
            "albums": it.get("albums") or [],
            "person_names": it.get("person_names") or [],
            "face_count": it.get("face_count", 0),
            "apple_labels": (it.get("apple_labels") or [])[:6],
            "is_blurry": bool(vm.get("is_blurry")) if vm else False,
            "is_dark": bool(vm.get("is_dark")) if vm else False,
            "stack_id": st_info["stack_id"] if st_info else None,
            "stack_kind": st_info["kind"] if st_info else None,
            "stack_count": st_info["count"] if st_info else 1,
        }

    sheet.save(SHEETS / f"{name}.jpg", "JPEG", quality=85)
    (SHEETS / f"{name}.json").write_text(
        json.dumps({"sheet": name, "per": per, "cells": cells_meta}, ensure_ascii=False, indent=1)
    )


def main():
    ap = argparse.ArgumentParser(description="Thumbnails, avatars, visual metrics, dedupe stacks & contact sheets.")
    ap.add_argument("--thumbs", action="store_true", help="Generate 1200px & 400px thumbnails and face avatars.")
    ap.add_argument("--dedupe", action="store_true", help="Compute visual_metrics.json and stacks.json.")
    ap.add_argument("--pilot", action="store_true", help="Render pilot contact sheets.")
    ap.add_argument("--per", type=int, default=None, choices=(4, 12, 16), help="Cells per contact sheet (default: 16).")
    ap.add_argument("--prefix", default=None, help="Contact sheet filename prefix (default: dc).")
    ap.add_argument(
        "--smart-skip",
        action="store_true",
        help="Omit non-best members of exact_duplicate stacks from contact sheets.",
    )
    ap.add_argument("--uuids-file", help="Optional JSON file with list of UUIDs to render.")
    ap.add_argument("--window-sec", type=int, default=180, help="Max retake window in seconds (default: 180).")
    a = ap.parse_args()

    THUMBS_S.mkdir(parents=True, exist_ok=True)
    AVATARS.mkdir(parents=True, exist_ok=True)
    SHEETS.mkdir(parents=True, exist_ok=True)

    media_path = DC / "media.json"
    if not media_path.exists():
        print(f"Missing {media_path}; run 1_inventory.py first.")
        return
    items = json.loads(media_path.read_text())
    if not items:
        print("0 items in media.json")
        return

    media_map = {it["uuid"]: it for it in items}
    home_country = infer_home_country(items)

    if a.thumbs:
        with ThreadPoolExecutor(8) as ex:
            failed = [x for x in ex.map(make_thumb, items) if x]
        print(f"thumbs done {len(items) - len(failed)}/{len(items)}; failed={failed[:10]}")

        people_path = DC / "people.json"
        if people_path.exists():
            people = json.loads(people_path.read_text())
            av_fail = []
            for person in people:
                err = make_avatar(person, media_map)
                if err:
                    av_fail.append(err)
            print(f"avatars done {len(people) - len(av_fail)}/{len(people)}; failed={av_fail[:10]}")

    metrics_path = DC / "visual_metrics.json"
    stacks_path = DC / "stacks.json"

    if a.dedupe:
        with ThreadPoolExecutor(8) as ex:
            pairs = list(ex.map(compute_metrics_one, items))
        metrics = {u: m for u, m in pairs if m is not None}
        metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=1))

        stacks = build_stacks(items, metrics, window_sec=a.window_sec)
        stacks_path.write_text(json.dumps(stacks, ensure_ascii=False, indent=1))

        kind_cnt = Counter(s["kind"] for s in stacks)
        reclaim_mb = sum(s["reclaimable_bytes"] for s in stacks) / (1024 ** 2)
        blurry = sum(1 for v in metrics.values() if v["is_blurry"])
        dark = sum(1 for v in metrics.values() if v["is_dark"])
        print(
            f"metrics={len(metrics)}/{len(items)} blurry={blurry} dark={dark}; "
            f"stacks={len(stacks)} {dict(kind_cnt)} reclaimable={reclaim_mb:.1f}MB"
        )
    else:
        metrics = json.loads(metrics_path.read_text()) if metrics_path.exists() else {}
        stacks = json.loads(stacks_path.read_text()) if stacks_path.exists() else []

    do_sheets = bool(
        a.pilot
        or a.uuids_file
        or a.smart_skip
        or a.per is not None
        or a.prefix is not None
        or (not a.thumbs and not a.dedupe)
    )
    if not do_sheets:
        return

    stack_by_uuid = {}
    exact_skip_uuids = set()
    for st in stacks:
        for mem in st.get("members", []):
            stack_by_uuid[mem["uuid"]] = {
                "stack_id": st["stack_id"],
                "kind": st["kind"],
                "count": st["count"],
                "is_best": mem["is_best"],
            }
            if st["kind"] == "exact_duplicate" and not mem["is_best"]:
                exact_skip_uuids.add(mem["uuid"])

    sheet_items = items
    if a.smart_skip and exact_skip_uuids:
        before = len(sheet_items)
        sheet_items = [it for it in sheet_items if it["uuid"] not in exact_skip_uuids]
        print(f"smart-skip: omitted {before - len(sheet_items)} non-best exact_duplicate item(s)")

    if a.pilot:
        n = len(sheet_items)
        i1 = int(n * 0.45) if n >= 24 else 0
        i2 = int(n * 0.80) if n >= 32 else min(max(0, n - 16), 16)
        built = []
        for name, sl, per in (
            ("pilot_12", sheet_items[i1 : i1 + 12], 12),
            ("pilot_16a", sheet_items[i1 : i1 + 16], 16),
            ("pilot_16b", sheet_items[i2 : i2 + 16], 16),
        ):
            if sl:
                render_sheet(sl, per, name, home_country, metrics, stack_by_uuid)
                built.append(name)
        print("pilot sheets written:", ", ".join(built))
        return

    if a.uuids_file:
        want = set(json.loads(Path(a.uuids_file).read_text()))
        sheet_items = [it for it in sheet_items if it["uuid"] in want]

    per = a.per if a.per is not None else 16
    prefix = a.prefix if a.prefix is not None else "dc"

    names = []
    for k, i in enumerate(range(0, len(sheet_items), per), 1):
        name = f"{prefix}_{k:04d}"
        render_sheet(sheet_items[i : i + per], per, name, home_country, metrics, stack_by_uuid)
        names.append(name)
    if not names:
        print("0 sheets built")
        return
    print(f"{len(names)} sheets built: {names[0]} .. {names[-1]} (per={per}, home_country={home_country})")


if __name__ == "__main__":
    main()
