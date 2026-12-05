"""Merge all ev_*.json (+ recheck_*.json) into data/events/annotations.json and produce a compact
chronological digest (data/events/timeline_digest.json) for top-down folder/album taxonomy design.

uv run scripts/events/4_timeline_summary.py --dump-low
"""
import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "data" / "events"


def load_annotations():
    media = {m["uuid"]: m for m in json.loads((EV / "media.json").read_text())}
    ann = {}
    for prefix in ("ev", "recheck"):
        for rp in sorted((EV / "results").glob(f"{prefix}_*.json")):
            sp = EV / "sheets" / rp.name
            if not sp.exists():
                continue
            cells = json.loads(sp.read_text())["cells"]
            for it in json.loads(rp.read_text()).get("items", []):
                c = cells.get(str(it.get("cell")))
                if not c:
                    continue
                u = c["uuid"]
                ann[u] = {
                    "uuid": u,
                    "kind": it["kind"],
                    "event_hint": it["event_hint"].strip(),
                    "scene": it["scene"].strip(),
                    "confidence": it["confidence"],
                    "source": f"{rp.stem}#{it['cell']}",
                }
    (EV / "annotations.json").write_text(json.dumps(ann, ensure_ascii=False, indent=1))
    return media, ann


def build_digest(media, ann):
    rows = []
    for u, m in sorted(media.items(), key=lambda kv: (kv[1]["taken_at"] or "", kv[0])):
        a = ann.get(u, {"kind": "unclear", "event_hint": "未標註", "scene": "", "confidence": "low", "source": ""})
        rows.append((m, a))

    country_cnt = Counter(m["country"] for m, _ in rows if m.get("country"))
    home_country = country_cnt.most_common(1)[0][0] if country_cnt else None

    def fmt_place(m):
        if m.get("country") and m["country"] != home_country:
            return f"{m['country']}/{m['city']}" if m.get("city") else m["country"]
        return m.get("city") or m.get("country") or "NoGPS"

    kind_cnt = Counter(a["kind"] for _, a in rows)
    conf_cnt = Counter(a["confidence"] for _, a in rows)

    by_hint = defaultdict(list)
    for m, a in rows:
        if a["kind"] in ("event", "theme"):
            by_hint[a["event_hint"]].append((m, a))

    blocks = []
    for hint, items in by_hint.items():
        cur = []
        for m, a in items:
            if cur and m["taken_at"] and cur[-1][0]["taken_at"]:
                d1 = datetime.fromisoformat(cur[-1][0]["taken_at"]).date()
                d2 = datetime.fromisoformat(m["taken_at"]).date()
                if (d2 - d1).days > 14:
                    blocks.append((hint, cur))
                    cur = []
            cur.append((m, a))
        if cur:
            blocks.append((hint, cur))

    block_summaries = []
    for hint, items in blocks:
        dates = [m["taken_at"][:10] for m, _ in items if m["taken_at"]]
        places = Counter(fmt_place(m) for m, _ in items)
        kinds = Counter(a["kind"] for _, a in items)
        persons = Counter(p for m, _ in items for p in (m.get("persons") or []))
        scenes = [a["scene"] for _, a in items[::max(1, len(items) // 5)]][:5]
        block_summaries.append({
            "event_hint": hint,
            "kind": kinds.most_common(1)[0][0],
            "count": len(items),
            "videos": sum(1 for m, _ in items if m["is_video"]),
            "nogps": sum(1 for m, _ in items if not m["has_gps"]),
            "start": dates[0] if dates else None,
            "end": dates[-1] if dates else None,
            "top_places": places.most_common(4),
            "top_persons": persons.most_common(4),
            "sample_scenes": scenes,
        })
    block_summaries.sort(key=lambda b: (b["start"] or "", -b["count"]))

    day_items = defaultdict(list)
    for m, a in rows:
        if a["kind"] in ("event", "theme") and m["taken_at"]:
            day_items[m["taken_at"][:10]].append((m, a))

    windows = []
    for d in sorted(day_items.keys()):
        dt = datetime.fromisoformat(d).date()
        if windows and (dt - windows[-1]["end_dt"]).days <= 2:
            windows[-1]["end_dt"] = dt
            windows[-1]["days"].append(d)
            windows[-1]["items"].extend(day_items[d])
        else:
            windows.append({"start_dt": dt, "end_dt": dt, "days": [d], "items": list(day_items[d])})

    window_summaries = []
    for w in windows:
        its = w["items"]
        if len(its) < 3:
            continue
        hints = Counter(a["event_hint"] for _, a in its)
        places = Counter(fmt_place(m) for m, _ in its)
        kinds = Counter(a["kind"] for _, a in its)
        scenes = [a["scene"] for _, a in its[::max(1, len(its) // 5)]][:5]
        window_summaries.append({
            "start": w["days"][0],
            "end": w["days"][-1],
            "days": len(w["days"]),
            "count": len(its),
            "kinds": dict(kinds),
            "top_hints": hints.most_common(5),
            "top_places": places.most_common(4),
            "sample_scenes": scenes,
        })

    digest = {
        "total_media": len(media),
        "annotated": len(ann),
        "missing": len(media) - len(ann),
        "home_country": home_country,
        "kind_counts": dict(kind_cnt),
        "confidence_counts": dict(conf_cnt),
        "top_events_global": Counter(a["event_hint"] for _, a in rows if a["kind"] == "event").most_common(80),
        "top_themes_global": Counter(a["event_hint"] for _, a in rows if a["kind"] == "theme").most_common(40),
        "top_casual_global": Counter(a["event_hint"] for _, a in rows if a["kind"] == "casual").most_common(20),
        "top_utility_global": Counter(a["event_hint"] for _, a in rows if a["kind"] == "utility").most_common(20),
        "windows_ge3": window_summaries,
        "blocks": block_summaries,
    }
    (EV / "timeline_digest.json").write_text(json.dumps(digest, ensure_ascii=False, indent=1))
    return digest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump-low", action="store_true")
    a = ap.parse_args()
    media, ann = load_annotations()
    d = build_digest(media, ann)
    print(f"annotated {d['annotated']}/{d['total_media']} (missing {d['missing']}) home_country={d['home_country']}")
    print("kinds:", d["kind_counts"])
    print("confidence:", d["confidence_counts"])
    print(f"date windows (>=3 event/theme items): {len(d['windows_ge3'])}, blocks: {len(d['blocks'])}")
    print("\nTop 35 event_hints (event):")
    for h, n in d["top_events_global"][:35]:
        print(f"  {n:4d}  {h}")
    print("\nTop 20 theme hints:")
    for h, n in d["top_themes_global"][:20]:
        print(f"  {n:4d}  {h}")
    if a.dump_low:
        low = [u for u, v in ann.items() if v["confidence"] == "low" or v["kind"] == "unclear"]
        out = EV / "recheck_uuids.json"
        out.write_text(json.dumps(low))
        print(f"low/unclear: {len(low)} -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
