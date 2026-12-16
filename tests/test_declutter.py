"""Comprehensive deterministic test suite for photo-declutter.

Uses ONLY Python 3.12 stdlib (unittest, tempfile, http.client, json, ...) + Pillow.
Never touches real Apple Photos or ROOT/data; all tests run in isolated temp dirs
via PHOTOCLEANER_DATA_DIR.

Also exposes `build_synthetic_library(base_dir)` for reuse by pilot/UI verification.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote, urlsplit

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DC = ROOT / "scripts" / "declutter"


# ---------------------------------------------------------------------------
# Synthetic image drawing helpers (pure Pillow, deterministic)
# ---------------------------------------------------------------------------

def _draw_landmark(w: int = 640, h: int = 480) -> Image.Image:
    """Draw a high-contrast geometric landmark scene with crisp edges."""
    img = Image.new("RGB", (w, h), (135, 195, 240))
    d = ImageDraw.Draw(img)
    # Sky gradient bands
    for y in range(0, h // 2, 8):
        shade = int(120 + (y / (h // 2)) * 80)
        d.rectangle([0, y, w, y + 8], fill=(shade, min(255, shade + 55), 245))
    # Sun
    d.ellipse([500, 40, 580, 120], fill=(255, 230, 90), outline=(255, 190, 40), width=4)
    # Ground
    d.rectangle([0, h // 2, w, h], fill=(60, 120, 65))
    # Road stripes
    d.polygon([(220, h // 2), (420, h // 2), (560, h), (80, h)], fill=(80, 80, 90))
    for y in range(h // 2 + 20, h, 40):
        d.rectangle([w // 2 - 6, y, w // 2 + 6, y + 20], fill=(245, 245, 230))
    # Tower with sharp lattice lines
    d.polygon([(295, 65), (345, 65), (380, h // 2), (260, h // 2)], fill=(195, 60, 45), outline=(40, 20, 20))
    for y in range(85, h // 2, 22):
        d.line([(265, y), (375, y)], fill=(255, 240, 220), width=3)
    for x in range(275, 370, 20):
        d.line([(x, 75), (x, h // 2)], fill=(50, 20, 20), width=2)
    # Buildings
    d.rectangle([30, 160, 170, h // 2], fill=(210, 200, 185), outline=(50, 50, 50), width=3)
    for wy in range(180, h // 2 - 15, 26):
        for wx in range(48, 155, 30):
            d.rectangle([wx, wy, wx + 18, wy + 16], fill=(40, 75, 115))
    d.rectangle([450, 180, 610, h // 2], fill=(175, 190, 205), outline=(40, 45, 55), width=3)
    for wy in range(200, h // 2 - 15, 26):
        for wx in range(468, 595, 30):
            d.rectangle([wx, wy, wx + 18, wy + 16], fill=(245, 235, 170))
    return img


def _draw_portrait(bg=(220, 235, 250), shirt=(50, 110, 185), smile: bool = True, w: int = 640, h: int = 480) -> Image.Image:
    """Draw a stylized portrait centered near (cx=0.5, cy=0.55 bottom-up -> y=0.45 top-down)."""
    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)
    # Background stripes for edge richness
    for x in range(0, w, 40):
        d.line([(x, 0), (x, h)], fill=(max(0, bg[0] - 18), max(0, bg[1] - 18), max(0, bg[2] - 18)), width=2)
    # Shoulders
    d.ellipse([160, 310, 480, 560], fill=shirt, outline=(30, 40, 60), width=4)
    # Head centered at (320, 216) -> cx=0.5, cy_top=0.45, cy_bottom_up=0.55
    d.ellipse([235, 130, 405, 302], fill=(242, 204, 172), outline=(80, 55, 40), width=4)
    # Hair
    d.pieslice([230, 115, 410, 250], start=180, end=360, fill=(45, 32, 25))
    # Eyes
    d.ellipse([278, 195, 302, 218], fill=(255, 255, 255), outline=(30, 30, 30), width=2)
    d.ellipse([338, 195, 362, 218], fill=(255, 255, 255), outline=(30, 30, 30), width=2)
    d.ellipse([286, 202, 296, 212], fill=(25, 25, 25))
    d.ellipse([346, 202, 356, 212], fill=(25, 25, 25))
    # Smile
    if smile:
        d.arc([285, 232, 355, 275], start=10, end=170, fill=(185, 55, 55), width=5)
    else:
        d.line([(295, 255), (345, 255)], fill=(120, 60, 60), width=4)
    return img


def _draw_receipt(w: int = 480, h: int = 640) -> Image.Image:
    """Draw a high-contrast receipt image."""
    img = Image.new("RGB", (w, h), (245, 245, 242))
    d = ImageDraw.Draw(img)
    d.rectangle([60, 30, w - 60, h - 30], fill=(255, 255, 255), outline=(180, 180, 180), width=2)
    d.text((155, 60), "RECEIPT #0492", fill=(20, 20, 20))
    d.line([(90, 95), (w - 90, 95)], fill=(40, 40, 40), width=2)
    for i, label in enumerate(["COFFEE      $4.50", "SANDWICH    $8.90", "COOKIE      $2.25", "TAX         $1.25"]):
        y = 125 + i * 48
        d.text((100, y), label, fill=(30, 30, 30))
        d.line([(100, y + 26), (w - 100, y + 26)], fill=(210, 210, 210), width=1)
    d.line([(90, 340), (w - 90, 340)], fill=(20, 20, 20), width=3)
    d.text((100, 365), "TOTAL      $16.90", fill=(10, 10, 10))
    # Fake barcode
    x = 120
    for idx in range(28):
        bw = 3 if idx % 2 == 0 else 6
        if idx % 3 != 0:
            d.rectangle([x, 450, x + bw, 560], fill=(15, 15, 15))
        x += bw + 3
    return img


def _draw_slide(w: int = 640, h: int = 480) -> Image.Image:
    """Draw a lecture slide image."""
    img = Image.new("RGB", (w, h), (24, 52, 92))
    d = ImageDraw.Draw(img)
    d.rectangle([36, 36, w - 36, 110], fill=(245, 248, 252))
    d.text((64, 65), "LECTURE 04: DISTRIBUTED SYSTEMS", fill=(20, 45, 85))
    for i in range(4):
        y = 155 + i * 68
        d.ellipse([64, y + 6, 80, y + 22], fill=(255, 205, 70))
        d.rectangle([100, y, 540 - i * 40, y + 26], fill=(220, 232, 245))
    d.rectangle([420, 310, 580, 420], fill=(70, 160, 140), outline=(255, 255, 255), width=3)
    return img


def _draw_qr(w: int = 480, h: int = 480) -> Image.Image:
    """Draw a crisp deterministic QR-code-like matrix."""
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    margin = 48
    cell = 16
    n = (w - 2 * margin) // cell
    for r in range(n):
        for c in range(n):
            in_corner = (
                (r < 5 and c < 5)
                or (r < 5 and c >= n - 5)
                or (r >= n - 5 and c < 5)
            )
            if in_corner or ((r * 7 + c * 13 + r * c) % 3 == 0):
                x0 = margin + c * cell
                y0 = margin + r * cell
                d.rectangle([x0, y0, x0 + cell - 1, y0 + cell - 1], fill=(0, 0, 0))
    return img


def _draw_downloaded_meme(color=(230, 80, 120), w: int = 560, h: int = 420) -> Image.Image:
    img = Image.new("RGB", (w, h), color)
    d = ImageDraw.Draw(img)
    d.rectangle([30, 30, w - 30, h - 30], fill=(255, 255, 255), outline=(20, 20, 20), width=5)
    d.rectangle([60, 70, w - 60, h - 130], fill=(color[0] // 2 + 100, color[1] // 2 + 80, color[2] // 2 + 80))
    d.text((150, h - 90), "FORWARDED MEME", fill=(20, 20, 20))
    return img


def _draw_filler(tint=(190, 185, 175), w: int = 640, h: int = 480) -> Image.Image:
    img = Image.new("RGB", (w, h), tint)
    d = ImageDraw.Draw(img)
    d.rectangle([100, 180, 540, 460], fill=(max(0, tint[0] - 25), max(0, tint[1] - 25), max(0, tint[2] - 25)))
    d.line([(0, 280), (w, 280)], fill=(120, 115, 105), width=4)
    return img


def _draw_event_scene(label: str, sky=(95, 165, 235), accent=(235, 85, 65), w: int = 640, h: int = 480) -> Image.Image:
    img = Image.new("RGB", (w, h), sky)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 300, w, h], fill=(75, 95, 85))
    d.rectangle([180, 120, 460, 300], fill=accent, outline=(255, 255, 255), width=4)
    d.polygon([(140, 120), (320, 40), (500, 120)], fill=(40, 45, 55))
    # Tiny stylized face for unnamed recurring person
    d.ellipse([270, 180, 370, 280], fill=(242, 204, 172), outline=(60, 40, 30), width=3)
    d.ellipse([295, 215, 308, 228], fill=(20, 20, 20))
    d.ellipse([332, 215, 345, 228], fill=(20, 20, 20))
    d.arc([298, 235, 342, 262], start=10, end=170, fill=(180, 50, 50), width=3)
    d.text((220, 360), label, fill=(255, 255, 255))
    return img


def _draw_video_frame(w: int = 640, h: int = 360) -> Image.Image:
    img = Image.new("RGB", (w, h), (35, 45, 65))
    d = ImageDraw.Draw(img)
    d.polygon([(260, 110), (260, 250), (400, 180)], fill=(250, 210, 75))
    d.rectangle([20, 20, w - 20, h - 20], outline=(180, 200, 230), width=4)
    return img


def _draw_exact_dup_base(w: int = 640, h: int = 480) -> Image.Image:
    """Distinct crisp image used for exact-duplicate pair (must differ from retake stack)."""
    img = Image.new("RGB", (w, h), (235, 195, 145))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 160], fill=(45, 115, 145))
    for i in range(6):
        x = 50 + i * 95
        d.rectangle([x, 190, x + 70, 420], fill=(40 + i * 30, 150 - i * 15, 80 + i * 25), outline=(25, 25, 25), width=3)
    d.ellipse([240, 25, 400, 140], fill=(255, 240, 120), outline=(200, 120, 20), width=4)
    d.line([(0, 420), (w, 420)], fill=(30, 30, 30), width=6)
    return img


def _draw_fav_stack_base(w: int = 640, h: int = 480) -> Image.Image:
    img = Image.new("RGB", (w, h), (110, 170, 125))
    d = ImageDraw.Draw(img)
    d.ellipse([120, 80, 520, 400], fill=(245, 215, 125), outline=(60, 45, 20), width=6)
    d.rectangle([220, 160, 420, 320], fill=(70, 100, 190), outline=(255, 255, 255), width=4)
    d.line([(120, 240), (520, 240)], fill=(40, 40, 40), width=4)
    d.line([(320, 80), (320, 400)], fill=(40, 40, 40), width=4)
    return img


def _save_jpg(img: Image.Image, path: Path, quality: int = 92) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=quality)
    return path


def build_synthetic_library(base_dir: Path) -> dict:
    """Create a deterministic 28-item synthetic library inside `base_dir`.

    Returns a dict with useful UUID lists / IDs for assertions.
    """
    base_dir = Path(base_dir)
    src_dir = base_dir / "source_images"
    dc_dir = base_dir / "declutter"
    ev_dir = base_dir / "events"
    for p in (src_dir, dc_dir, ev_dir):
        p.mkdir(parents=True, exist_ok=True)

    items: list[dict] = []

    def add_item(
        uuid: str,
        img: Image.Image,
        taken_at: str,
        *,
        filename: str | None = None,
        size_bytes: int | None = None,
        is_video: bool = False,
        duration: float | None = None,
        has_gps: bool = True,
        country: str | None = "台灣",
        city: str | None = "台北",
        place_name: str | None = "台北",
        camera: str | None = "Apple iPhone 15 Pro",
        has_exif_camera: bool = True,
        imported_by_app: str | None = None,
        imported_by_bundle: str | None = None,
        favorite: bool = False,
        has_adjustments: bool = False,
        albums: list[str] | None = None,
        burst: bool = False,
        burst_selected: bool = False,
        burst_uuid_group: str | None = None,
        faces_meta: list[dict] | None = None,
        apple_scores: dict | None = None,
        apple_labels: list[str] | None = None,
        apple_duplicates: list[str] | None = None,
        save_quality: int = 92,
    ):
        fname = filename or f"{uuid}.jpg"
        fpath = _save_jpg(img, src_dir / fname, quality=save_quality)
        fsize = size_bytes if size_bytes is not None else fpath.stat().st_size
        fm = faces_meta or []
        p_uuids = [f["person_uuid"] for f in fm if f.get("person_uuid")]
        p_names = [f["name"] for f in fm if f.get("name")]
        items.append({
            "uuid": uuid,
            "filename": fname,
            "taken_at": taken_at,
            "size_bytes": fsize,
            "width": img.width,
            "height": img.height,
            "is_video": is_video,
            "duration": duration,
            "is_screenshot": False,
            "has_gps": has_gps,
            "country": country,
            "city": city,
            "place_name": place_name,
            "camera": camera,
            "has_exif_camera": has_exif_camera,
            "imported_by_app": imported_by_app,
            "imported_by_bundle": imported_by_bundle,
            "favorite": favorite,
            "has_adjustments": has_adjustments,
            "albums": list(albums or []),
            "shared": False,
            "syndicated": False,
            "selfie": False,
            "portrait": False,
            "live_photo": False,
            "burst": burst,
            "burst_key": burst_uuid_group,
            "burst_selected": burst_selected,
            "burst_uuid_group": burst_uuid_group,
            "person_uuids": p_uuids,
            "person_names": p_names,
            "face_count": len(fm),
            "pet_count": sum(1 for f in fm if f.get("is_pet")),
            "faces_meta": fm,
            "apple_scores": apple_scores if apple_scores is not None else {},
            "apple_labels": list(apple_labels or []),
            "apple_duplicates": list(apple_duplicates or []),
            "original_local": str(fpath),
            "derivatives": [],
        })

    # 1. Exact duplicate pair (2 items, different dates, one LINE import without EXIF)
    dup_img = _draw_exact_dup_base()
    add_item(
        "dup-orig-0001", dup_img, "2025-05-01T10:00:00",
        size_bytes=2_400_000,
        has_exif_camera=True,
        camera="Apple iPhone 15 Pro",
        apple_scores={"overall": 0.72, "curation": 0.70, "failure": 0.05, "noise": 0.05, "sharply_focused": 0.85},
        apple_labels=["Building", "Outdoor"],
    )
    add_item(
        "dup-copy-0002", dup_img, "2025-06-15T12:00:00",
        size_bytes=1_100_000,
        has_exif_camera=False,
        camera=None,
        imported_by_app="LINE",
        imported_by_bundle="jp.naver.line",
        apple_scores={"overall": 0.65, "curation": 0.60, "failure": 0.08, "noise": 0.08, "sharply_focused": 0.80},
        apple_labels=["Building", "Outdoor"],
    )

    # 2. 4-shot retake stack (timestamps 5s apart: 1 sharp + 2 blurred + 1 dark)
    lm_sharp = _draw_landmark()
    w_lm, h_lm = lm_sharp.size
    lm_blur1 = lm_sharp.crop((6, 0, w_lm, h_lm)).resize((w_lm, h_lm), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=4.0))
    lm_blur2 = lm_sharp.crop((0, 6, w_lm - 4, h_lm)).resize((w_lm, h_lm), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=6.0))
    lm_dark = ImageEnhance.Brightness(lm_sharp.crop((4, 4, w_lm, h_lm)).resize((w_lm, h_lm), Image.Resampling.BILINEAR)).enhance(0.45)
    add_item(
        "retake-0001-sharp", lm_sharp, "2025-07-10T14:00:00",
        size_bytes=3_200_000,
        country="日本", city="京都", place_name="京都",
        apple_scores={"overall": 0.82, "curation": 0.80, "failure": 0.02, "noise": 0.03, "sharply_focused": 0.92},
        apple_labels=["Landmark", "Tower", "Outdoor"],
    )
    add_item(
        "retake-0002-blur1", lm_blur1, "2025-07-10T14:00:05",
        size_bytes=2_600_000,
        country="日本", city="京都", place_name="京都",
        apple_scores={"overall": 0.45, "curation": 0.40, "failure": 0.25, "noise": 0.15, "sharply_focused": 0.35},
        apple_labels=["Landmark", "Tower", "Outdoor"],
    )
    add_item(
        "retake-0003-blur2", lm_blur2, "2025-07-10T14:00:10",
        size_bytes=2_400_000,
        country="日本", city="京都", place_name="京都",
        apple_scores={"overall": 0.38, "curation": 0.35, "failure": 0.35, "noise": 0.20, "sharply_focused": 0.22},
        apple_labels=["Landmark", "Tower", "Outdoor"],
    )
    add_item(
        "retake-0004-dark", lm_dark, "2025-07-10T14:00:15",
        size_bytes=2_100_000,
        country="日本", city="京都", place_name="京都",
        apple_scores={"overall": 0.40, "curation": 0.38, "failure": 0.30, "noise": 0.22, "sharply_focused": 0.55},
        apple_labels=["Landmark", "Tower", "Outdoor"],
    )

    # 3. 3-shot portrait burst of protected person "小明" (NOT favorite!)
    ming_face_smile = [{
        "person_uuid": "p_ming", "name": "小明", "quality": 0.9,
        "has_smile": True, "eye_state": "open", "is_pet": False,
        "cx": 0.5, "cy": 0.55, "size": 0.28,
    }]
    ming_face_plain = [{
        "person_uuid": "p_ming", "name": "小明", "quality": 0.4,
        "has_smile": False, "eye_state": "closed", "is_pet": False,
        "cx": 0.5, "cy": 0.55, "size": 0.28,
    }]
    ming_sharp = _draw_portrait(smile=True)
    ming_blur1 = _draw_portrait(smile=False).filter(ImageFilter.GaussianBlur(radius=4.5))
    ming_blur2 = _draw_portrait(smile=False).filter(ImageFilter.GaussianBlur(radius=6.0))
    add_item(
        "ming-burst-0001-best", ming_sharp, "2025-08-01T16:10:00",
        size_bytes=2_900_000,
        burst=True, burst_selected=True, burst_uuid_group="burst_ming_1",
        faces_meta=ming_face_smile, favorite=False,
        apple_scores={"overall": 0.85, "curation": 0.82, "failure": 0.02, "noise": 0.04, "sharply_focused": 0.90},
        apple_labels=["Person", "Portrait"],
    )
    add_item(
        "ming-burst-0002-blur", ming_blur1, "2025-08-01T16:10:01",
        size_bytes=2_500_000,
        burst=True, burst_selected=False, burst_uuid_group="burst_ming_1",
        faces_meta=ming_face_plain, favorite=False,
        apple_scores={"overall": 0.42, "curation": 0.35, "failure": 0.30, "noise": 0.15, "sharply_focused": 0.30},
        apple_labels=["Person", "Portrait"],
    )
    add_item(
        "ming-burst-0003-blur", ming_blur2, "2025-08-01T16:10:02",
        size_bytes=2_450_000,
        burst=True, burst_selected=False, burst_uuid_group="burst_ming_1",
        faces_meta=ming_face_plain, favorite=False,
        apple_scores={"overall": 0.35, "curation": 0.30, "failure": 0.40, "noise": 0.20, "sharply_focused": 0.20},
        apple_labels=["Person", "Portrait"],
    )

    # 4. Favorite shot inside a stack (must ALWAYS be hard-shielded even when allow_dedupe_on_shielded=True!)
    fav_base = _draw_fav_stack_base()
    fav_blur = fav_base.filter(ImageFilter.GaussianBlur(radius=3.5))
    add_item(
        "fav-stack-0001-fav", fav_blur, "2025-08-05T11:00:00",
        size_bytes=1_900_000,
        favorite=True,
        apple_scores={"overall": 0.50, "curation": 0.45, "failure": 0.20, "noise": 0.10, "sharply_focused": 0.40},
        apple_labels=["Art", "Circle"],
    )
    add_item(
        "fav-stack-0002-sharp", fav_base, "2025-08-05T11:00:04",
        size_bytes=2_200_000,
        favorite=False,
        apple_scores={"overall": 0.80, "curation": 0.78, "failure": 0.03, "noise": 0.03, "sharply_focused": 0.90},
        apple_labels=["Art", "Circle"],
    )

    # 5. Failed / blurry / dark pocket shots (2 pitch-black frames must NOT merge as exact duplicates!)
    black_img = Image.new("RGB", (640, 480), (0, 0, 0))
    add_item(
        "pocket-black-0001", black_img, "2025-08-10T02:00:00",
        size_bytes=320_000,
        apple_scores={"overall": 0.05, "curation": 0.05, "failure": 0.95, "noise": 0.50, "sharply_focused": 0.01},
        apple_labels=["Dark"],
    )
    add_item(
        "pocket-black-0002", black_img, "2025-09-12T03:00:00",
        size_bytes=310_000,
        apple_scores={"overall": 0.04, "curation": 0.04, "failure": 0.96, "noise": 0.52, "sharply_focused": 0.01},
        apple_labels=["Dark"],
    )
    severe_blur = lm_sharp.filter(ImageFilter.GaussianBlur(radius=14.0))
    add_item(
        "pocket-blur-0003", severe_blur, "2025-08-11T09:15:00",
        size_bytes=480_000,
        apple_scores={"overall": 0.12, "curation": 0.10, "failure": 0.85, "noise": 0.30, "sharply_focused": 0.05},
        apple_labels=["Blur"],
    )

    # 6. Ephemeral utility shots (receipt, lecture slide, QR code)
    add_item(
        "util-receipt-0001", _draw_receipt(), "2025-08-15T13:20:00",
        size_bytes=950_000,
        apple_scores={"overall": 0.45, "curation": 0.30, "failure": 0.10, "noise": 0.05, "sharply_focused": 0.78},
        apple_labels=["Receipt", "Document", "Text"],
    )
    add_item(
        "util-slide-0002", _draw_slide(), "2025-08-16T10:00:00",
        size_bytes=1_050_000,
        apple_scores={"overall": 0.48, "curation": 0.32, "failure": 0.08, "noise": 0.05, "sharply_focused": 0.80},
        apple_labels=["Slide", "Presentation", "Text"],
    )
    add_item(
        "util-qr-0003", _draw_qr(), "2025-08-17T18:30:00",
        size_bytes=620_000,
        apple_scores={"overall": 0.40, "curation": 0.25, "failure": 0.05, "noise": 0.02, "sharply_focused": 0.90},
        apple_labels=["QR Code", "Document"],
    )

    # 7. Downloaded / irrelevant shots (LINE, no EXIF camera)
    add_item(
        "dl-line-0001", _draw_downloaded_meme((230, 80, 120)), "2025-08-20T21:00:00",
        size_bytes=780_000,
        has_exif_camera=False, camera=None,
        imported_by_app="LINE", imported_by_bundle="jp.naver.line",
        apple_scores={"overall": 0.42, "curation": 0.30, "failure": 0.08, "noise": 0.08, "sharply_focused": 0.75},
        apple_labels=["Text", "Graphics"],
    )
    add_item(
        "dl-line-0002", _draw_downloaded_meme((75, 165, 220)), "2025-08-21T22:10:00",
        size_bytes=810_000,
        has_exif_camera=False, camera=None,
        imported_by_app="LINE", imported_by_bundle="jp.naver.line",
        apple_scores={"overall": 0.40, "curation": 0.28, "failure": 0.08, "noise": 0.08, "sharply_focused": 0.72},
        apple_labels=["Text", "Graphics"],
    )

    # 8. Mundane filler snaps
    add_item(
        "filler-desk-0001", _draw_filler((190, 185, 175)), "2025-08-25T15:00:00",
        size_bytes=1_200_000,
        apple_scores={"overall": 0.35, "curation": 0.25, "failure": 0.12, "noise": 0.12, "sharply_focused": 0.60},
        apple_labels=["Desk", "Indoor"],
    )
    add_item(
        "filler-wall-0002", _draw_filler((170, 180, 190)), "2025-08-26T16:00:00",
        size_bytes=1_150_000,
        apple_scores={"overall": 0.33, "curation": 0.24, "failure": 0.14, "noise": 0.12, "sharply_focused": 0.58},
        apple_labels=["Wall", "Indoor"],
    )

    # 9. Precious event/person memories matching EV/proposal.json + unnamed recurring face cluster #1
    unnamed_face = [{
        "person_uuid": "p_unnamed_1", "name": "未命名人物 #1", "quality": 0.85,
        "has_smile": True, "eye_state": "open", "is_pet": False,
        "cx": 0.5, "cy": 0.52, "size": 0.22,
    }]
    add_item(
        "event-tokyo-0001", _draw_event_scene("TOKYO DAY 1", (85, 155, 235), (225, 75, 55)),
        "2025-09-01T11:00:00",
        size_bytes=3_500_000,
        country="日本", city="東京", place_name="東京淺草寺",
        faces_meta=unnamed_face,
        albums=["2025 精選"],
        apple_scores={"overall": 0.90, "curation": 0.88, "failure": 0.01, "noise": 0.02, "sharply_focused": 0.95},
        apple_labels=["Temple", "Travel", "Person"],
    )
    add_item(
        "event-tokyo-0002", _draw_event_scene("TOKYO DAY 2", (120, 180, 240), (65, 145, 200)),
        "2025-09-02T14:30:00",
        size_bytes=3_400_000,
        country="日本", city="東京", place_name="東京澀谷",
        faces_meta=unnamed_face,
        apple_scores={"overall": 0.87, "curation": 0.85, "failure": 0.02, "noise": 0.03, "sharply_focused": 0.92},
        apple_labels=["City", "Travel", "Person"],
    )
    add_item(
        "event-tokyo-0003", _draw_event_scene("TOKYO NIGHT", (30, 45, 95), (235, 165, 55)),
        "2025-09-03T19:45:00",
        size_bytes=3_300_000,
        country="日本", city="東京", place_name="東京晴空塔",
        faces_meta=unnamed_face,
        apple_scores={"overall": 0.86, "curation": 0.83, "failure": 0.03, "noise": 0.05, "sharply_focused": 0.88},
        apple_labels=["Night", "Travel", "Tower"],
    )

    # 10. Extra memory items for topic / date-range / keyword shield testing
    add_item(
        "mem-grad-0001", _draw_event_scene("GRADUATION 2025", (150, 200, 240), (40, 50, 110)),
        "2025-06-20T15:00:00",
        filename="graduation_ceremony_01.jpg",
        size_bytes=3_100_000,
        country="台灣", city="台北", place_name="台北校園",
        faces_meta=ming_face_smile,
        apple_scores={"overall": 0.88, "curation": 0.85, "failure": 0.02, "noise": 0.03, "sharply_focused": 0.90},
        apple_labels=["Graduation", "Person"],
    )
    add_item(
        "mem-grad-0002", _draw_event_scene("GRAD PARTY", (170, 130, 210), (220, 120, 60)),
        "2025-06-21T20:00:00",
        filename="grad_party_02.jpg",
        size_bytes=2_800_000,
        country="台灣", city="台北", place_name="台北餐廳",
        apple_scores={"overall": 0.82, "curation": 0.78, "failure": 0.04, "noise": 0.06, "sharply_focused": 0.85},
        apple_labels=["Party", "Indoor"],
    )
    add_item(
        "mem-beach-0001", _draw_event_scene("KENTING BEACH", (90, 200, 245), (240, 210, 130)),
        "2025-10-05T16:00:00",
        filename="kenting_sunset_trip.jpg",
        size_bytes=2_950_000,
        country="台灣", city="墾丁", place_name="墾丁海邊",
        apple_scores={"overall": 0.84, "curation": 0.80, "failure": 0.03, "noise": 0.04, "sharply_focused": 0.87},
        apple_labels=["Beach", "Sunset", "Ocean"],
    )

    # 11. Large video item (is_video=True, 85 MB, 2.0s)
    add_item(
        "video-big-0001", _draw_video_frame(), "2025-09-20T18:00:00",
        filename="big_clip.mov",
        size_bytes=85_000_000,
        is_video=True,
        duration=2.0,
        apple_scores={"overall": 0.50, "curation": 0.45, "failure": 0.10, "noise": 0.08, "sharply_focused": 0.70},
        apple_labels=["Video"],
    )

    # Sort chronologically by (taken_at, uuid)
    items.sort(key=lambda x: (x["taken_at"] or "", x["uuid"]))
    assert len(items) == 28, f"Expected 28 synthetic items, got {len(items)}"

    people = [
        {
            "person_uuid": "p_ming",
            "name": "小明",
            "is_named": True,
            "is_pet": False,
            "photo_count": 4,
            "key_photo_uuid": "ming-burst-0001-best",
            "key_face_box": {"cx": 0.5, "cy": 0.55, "size": 0.28},
        },
        {
            "person_uuid": "p_unnamed_1",
            "name": "未命名人物 #1",
            "is_named": False,
            "is_pet": False,
            "photo_count": 3,
            "key_photo_uuid": "event-tokyo-0001",
            "key_face_box": {"cx": 0.5, "cy": 0.52, "size": 0.22},
        },
    ]

    ev_proposal = {
        "folders": [
            {
                "id": "f_2025_travel",
                "name": "2025 旅行",
                "albums": [
                    {
                        "id": "alb_tokyo",
                        "name": "東京行",
                        "approved": True,
                        "reason": "2025 年 9 月東京旅遊",
                        "items": [
                            {"uuid": "event-tokyo-0001", "tag": "core"},
                            {"uuid": "event-tokyo-0002", "tag": "core"},
                            {"uuid": "event-tokyo-0003", "tag": "core"},
                        ],
                    }
                ],
            }
        ]
    }

    (dc_dir / "media.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    (dc_dir / "people.json").write_text(json.dumps(people, ensure_ascii=False, indent=2), encoding="utf-8")
    (ev_dir / "proposal.json").write_text(json.dumps(ev_proposal, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "base_dir": base_dir,
        "dc_dir": dc_dir,
        "ev_dir": ev_dir,
        "total_items": len(items),
        "uuids": [i["uuid"] for i in items],
        "dup_pair": ["dup-orig-0001", "dup-copy-0002"],
        "retake_stack": ["retake-0001-sharp", "retake-0002-blur1", "retake-0003-blur2", "retake-0004-dark"],
        "ming_burst": ["ming-burst-0001-best", "ming-burst-0002-blur", "ming-burst-0003-blur"],
        "fav_stack": ["fav-stack-0001-fav", "fav-stack-0002-sharp"],
        "black_frames": ["pocket-black-0001", "pocket-black-0002"],
        "event_tokyo": ["event-tokyo-0001", "event-tokyo-0002", "event-tokyo-0003"],
        "video": "video-big-0001",
    }


def _run_script(script_name: str, args: list[str], data_dir: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PHOTOCLEANER_DATA_DIR"] = str(data_dir)
    cmd = [sys.executable, str(SCRIPTS_DC / script_name), *args]
    return subprocess.run(cmd, env=env, cwd=str(ROOT), capture_output=True, text=True)


def _make_valid_result(sheet_meta: dict, *, override: dict[int, dict] | None = None) -> dict:
    """Construct a schema-valid worker result JSON matching `sheet_meta`."""
    override = override or {}
    items_out = []
    cells = sheet_meta["cells"]
    for cell_key in sorted(cells.keys(), key=lambda x: int(x) if str(x).isdigit() else str(x)):
        idx = int(cell_key) if str(cell_key).isdigit() else cell_key
        cell_val = cells[cell_key]
        u = cell_val["uuid"] if isinstance(cell_val, dict) else cell_val
        if idx in override:
            entry = {"cell": idx, "uuid": u, **override[idx]}
        elif u.startswith("pocket-"):
            entry = {
                "cell": idx, "uuid": u,
                "verdict": "delete_strong", "bucket": "failed_blurry",
                "sub_tag": "全黑/嚴重模糊", "topic": "誤觸廢片",
                "memory_value": 1, "confidence": "high",
                "why": "畫面全黑或嚴重模糊無法辨識",
            }
        elif u.startswith("util-"):
            entry = {
                "cell": idx, "uuid": u,
                "verdict": "delete_strong", "bucket": "ephemeral_utility",
                "sub_tag": "單據/簡報/QR", "topic": "臨時記錄",
                "memory_value": 1, "confidence": "high",
                "why": "一次性臨時工具性畫面",
            }
        elif u.startswith("dl-"):
            entry = {
                "cell": idx, "uuid": u,
                "verdict": "delete_strong", "bucket": "downloaded_irrelevant",
                "sub_tag": "LINE迷因", "topic": "網路下載",
                "memory_value": 1, "confidence": "high",
                "why": "外部轉傳無關圖檔",
            }
        elif u.startswith("filler-"):
            entry = {
                "cell": idx, "uuid": u,
                "verdict": "delete_likely", "bucket": "mundane_filler",
                "sub_tag": "日常雜拍", "topic": "隨手拍",
                "memory_value": 2, "confidence": "medium",
                "why": "無明顯主體的日常雜拍",
            }
        elif u.startswith("video-"):
            entry = {
                "cell": idx, "uuid": u,
                "verdict": "borderline", "bucket": "irrelevant_others",
                "sub_tag": "短影片", "topic": "短片",
                "memory_value": 2, "confidence": "low",
                "why": "佔容量短影片待確認",
            }
        else:
            entry = {
                "cell": idx, "uuid": u,
                "verdict": "keep", "bucket": "keep_memory",
                "sub_tag": "重要回憶", "topic": "東京旅行" if u.startswith("event-tokyo") else ("畢業典禮" if u.startswith("mem-grad") else "旅遊紀錄"),
                "memory_value": 5, "confidence": "high",
                "why": "清晰的旅遊或人物回憶",
            }
        items_out.append(entry)
    return {"sheet": sheet_meta["sheet"], "items": items_out}


# ---------------------------------------------------------------------------
# Test Suite 1: Pipeline Scripts (2_thumbs_dedupe, 3_validate, 4_build_plan)
# ---------------------------------------------------------------------------

class TestDeclutterPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pc_test_pipe_")
        self.base = Path(self.tmp.name)
        self.fx = build_synthetic_library(self.base)
        self.dc = self.fx["dc_dir"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_thumbs_dedupe_and_smart_skip(self):
        res = _run_script("2_thumbs_dedupe.py", ["--thumbs", "--dedupe", "--per", "16", "--smart-skip"], self.base)
        self.assertEqual(res.returncode, 0, f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}")

        # Thumbs created for every item
        for u in self.fx["uuids"]:
            self.assertTrue((self.dc / "thumbs" / f"{u}.jpg").exists(), f"missing large thumb for {u}")
            self.assertTrue((self.dc / "thumbs" / "s" / f"{u}.jpg").exists(), f"missing small thumb for {u}")

        # Avatars created for named and unnamed recurring face clusters
        for puid in ("p_ming", "p_unnamed_1"):
            av = self.dc / "avatars" / f"{puid}.jpg"
            self.assertTrue(av.exists(), f"missing avatar {av}")
            with Image.open(av) as im:
                self.assertEqual(im.size, (160, 160))

        # visual_metrics.json checks
        vm = json.loads((self.dc / "visual_metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(len(vm), self.fx["total_items"])
        self.assertTrue(vm["pocket-black-0001"]["is_dark"])
        self.assertTrue(vm["pocket-black-0002"]["is_dark"])
        self.assertTrue(vm["pocket-blur-0003"]["is_blurry"])
        self.assertGreater(vm["retake-0001-sharp"]["sharpness"], vm["retake-0002-blur1"]["sharpness"])

        # stacks.json checks
        stacks = json.loads((self.dc / "stacks.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(stacks), 4)

        def find_stack(member_uuid: str) -> dict | None:
            for st in stacks:
                if any(m["uuid"] == member_uuid for m in st["members"]):
                    return st
            return None

        # Exact duplicate pair grouped and original kept as best
        dup_st = find_stack("dup-orig-0001")
        self.assertIsNotNone(dup_st)
        self.assertEqual(dup_st["kind"], "exact_duplicate")
        self.assertEqual({m["uuid"] for m in dup_st["members"]}, set(self.fx["dup_pair"]))
        self.assertEqual(dup_st["recommended_keep_uuid"], "dup-orig-0001")

        # Retake stack grouped and sharp shot kept as best
        retake_st = find_stack("retake-0001-sharp")
        self.assertIsNotNone(retake_st)
        self.assertEqual(retake_st["kind"], "retake")
        self.assertEqual({m["uuid"] for m in retake_st["members"]}, set(self.fx["retake_stack"]))
        self.assertEqual(retake_st["recommended_keep_uuid"], "retake-0001-sharp")

        # Ming burst grouped and sharp smiling shot kept as best
        ming_st = find_stack("ming-burst-0001-best")
        self.assertIsNotNone(ming_st)
        self.assertEqual(ming_st["kind"], "burst")
        self.assertEqual({m["uuid"] for m in ming_st["members"]}, set(self.fx["ming_burst"]))
        self.assertEqual(ming_st["recommended_keep_uuid"], "ming-burst-0001-best")

        # Two pitch-black frames must NOT be falsely merged into an exact_duplicate stack
        for bu in self.fx["black_frames"]:
            bst = find_stack(bu)
            if bst is not None:
                self.assertNotEqual(bst["kind"], "exact_duplicate", "black frames falsely merged as exact_duplicate")

        # --smart-skip omits non-best member of exact_duplicate stack from sheets
        sheet_uuids = set()
        sheet_jsons = sorted((self.dc / "sheets").glob("dc_*.json"))
        self.assertGreaterEqual(len(sheet_jsons), 1)
        for sj in sheet_jsons:
            meta = json.loads(sj.read_text(encoding="utf-8"))
            self.assertTrue((self.dc / "sheets" / f"{meta['sheet']}.jpg").exists())
            for cell_val in meta["cells"].values():
                sheet_uuids.add(cell_val["uuid"] if isinstance(cell_val, dict) else cell_val)
        self.assertIn("dup-orig-0001", sheet_uuids)
        self.assertNotIn("dup-copy-0002", sheet_uuids)

    def test_validate_schema_and_consistency(self):
        res = _run_script("2_thumbs_dedupe.py", ["--thumbs", "--dedupe", "--per", "16", "--smart-skip"], self.base)
        self.assertEqual(res.returncode, 0, res.stderr)

        sheet_meta = json.loads((self.dc / "sheets" / "dc_0001.json").read_text(encoding="utf-8"))
        results_dir = self.dc / "results"
        results_dir.mkdir(parents=True, exist_ok=True)
        out_path = results_dir / "dc_0001.json"

        # Valid JSON passes
        out_path.write_text(json.dumps(_make_valid_result(sheet_meta), ensure_ascii=False, indent=2), encoding="utf-8")
        v = _run_script("3_validate.py", ["dc_0001"], self.base)
        self.assertEqual(v.returncode, 0, f"expected valid, got: {v.stdout}\n{v.stderr}")

        # Bad verdict fails
        bad = _make_valid_result(sheet_meta)
        bad["items"][0]["verdict"] = "nuke_it"
        out_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        v = _run_script("3_validate.py", ["dc_0001"], self.base)
        self.assertNotEqual(v.returncode, 0)

        # Bad bucket fails
        bad = _make_valid_result(sheet_meta)
        bad["items"][0]["bucket"] = "unknown_bucket"
        out_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        v = _run_script("3_validate.py", ["dc_0001"], self.base)
        self.assertNotEqual(v.returncode, 0)

        # Missing cell fails
        bad = _make_valid_result(sheet_meta)
        bad["items"] = bad["items"][:-1]
        out_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        v = _run_script("3_validate.py", ["dc_0001"], self.base)
        self.assertNotEqual(v.returncode, 0)

        # Inconsistent delete_strong + memory_value=5 fails
        bad = _make_valid_result(sheet_meta)
        bad["items"][0].update({
            "verdict": "delete_strong",
            "bucket": "failed_blurry",
            "memory_value": 5,
            "confidence": "high",
        })
        out_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        v = _run_script("3_validate.py", ["dc_0001"], self.base)
        self.assertNotEqual(v.returncode, 0)

    def test_build_plan_heuristic_and_vision_and_recheck(self):
        res = _run_script("2_thumbs_dedupe.py", ["--thumbs", "--dedupe", "--per", "16", "--smart-skip"], self.base)
        self.assertEqual(res.returncode, 0, res.stderr)

        # 1) Heuristic-only mode
        h = _run_script("4_build_plan.py", ["--heuristic-only", "--stats"], self.base)
        self.assertEqual(h.returncode, 0, f"stderr:\n{h.stderr}\nstdout:\n{h.stdout}")
        triage_h = json.loads((self.dc / "triage.json").read_text(encoding="utf-8"))
        self.assertEqual(triage_h["mode"], "heuristic")
        self.assertEqual(len(triage_h["buckets_meta"]), 8)
        self.assertEqual(len(triage_h["items"]), self.fx["total_items"])
        self.assertEqual(triage_h["items"]["event-tokyo-0001"]["event_album"], "東京行")

        # 2) Vision mode (with propagated exact-duplicate annotation)
        results_dir = self.dc / "results"
        results_dir.mkdir(parents=True, exist_ok=True)
        for sj in sorted((self.dc / "sheets").glob("dc_*.json")):
            meta = json.loads(sj.read_text(encoding="utf-8"))
            (results_dir / sj.name).write_text(
                json.dumps(_make_valid_result(meta), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        vp = _run_script("4_build_plan.py", ["--stats"], self.base)
        self.assertEqual(vp.returncode, 0, f"stderr:\n{vp.stderr}\nstdout:\n{vp.stdout}")

        triage_v = json.loads((self.dc / "triage.json").read_text(encoding="utf-8"))
        self.assertEqual(triage_v["mode"], "vision")
        self.assertEqual(len(triage_v["items"]), self.fx["total_items"])
        self.assertEqual(triage_v["items"]["event-tokyo-0001"]["event_album"], "東京行")
        self.assertTrue((self.dc / "annotations.json").exists())
        ann = json.loads((self.dc / "annotations.json").read_text(encoding="utf-8"))
        self.assertIn("dup-copy-0002", ann)
        self.assertTrue(
            str(ann["dup-copy-0002"].get("source", "")).startswith("propagated:dup-orig-0001"),
            f"expected propagated source on dup-copy-0002, got {ann['dup-copy-0002'].get('source')}",
        )

        # 3) --dump-recheck
        rc = _run_script("4_build_plan.py", ["--dump-recheck"], self.base)
        self.assertEqual(rc.returncode, 0, f"stderr:\n{rc.stderr}")
        recheck_path = self.dc / "recheck_uuids.json"
        self.assertTrue(recheck_path.exists())
        recheck = json.loads(recheck_path.read_text(encoding="utf-8"))
        self.assertIsInstance(recheck, list)


# ---------------------------------------------------------------------------
# Test Suite 2: FastAPI Backend (routes, traversal, shields, dry_run, delete)
# ---------------------------------------------------------------------------

def _asgi_request(asgi_app, method: str, target: str, body: dict | None = None) -> tuple[int, bytes, dict]:
    """Send a real ASGI 3.0 HTTP request in-process with zero sockets/httpx."""
    parts = urlsplit(target)
    raw_path = parts.path.encode("latin-1")
    path = unquote(parts.path)
    query_string = parts.query.encode("latin-1")
    payload = json.dumps(body).encode("utf-8") if body is not None else b""
    headers = []
    if body is not None:
        headers.append((b"content-type", b"application/json"))
        headers.append((b"content-length", str(len(payload)).encode("ascii")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": raw_path,
        "query_string": query_string,
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8765),
    }

    async def _run():
        nonlocal status_code
        sent_body = False
        done = asyncio.Event()

        async def receive():
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                for k, v in message.get("headers") or []:
                    resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    done.set()

        await asgi_app(scope, receive, send)

    status_code = 500
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []
    asyncio.run(_run())
    return status_code, b"".join(chunks), resp_headers


class TestDeclutterBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="pc_test_api_")
        cls.base = Path(cls.tmp.name)
        cls.fx = build_synthetic_library(cls.base)

        # Build thumbs, dedupe, and vision triage.json
        r1 = _run_script("2_thumbs_dedupe.py", ["--thumbs", "--dedupe", "--per", "16", "--smart-skip"], cls.base)
        assert r1.returncode == 0, f"2_thumbs_dedupe failed: {r1.stderr}"
        results_dir = cls.fx["dc_dir"] / "results"
        results_dir.mkdir(parents=True, exist_ok=True)
        for sj in sorted((cls.fx["dc_dir"] / "sheets").glob("dc_*.json")):
            meta = json.loads(sj.read_text(encoding="utf-8"))
            (results_dir / sj.name).write_text(
                json.dumps(_make_valid_result(meta), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        r2 = _run_script("4_build_plan.py", [], cls.base)
        assert r2.returncode == 0, f"4_build_plan failed: {r2.stderr}"

        # Load/reload app.py with PHOTOCLEANER_DATA_DIR pointing to temp dir
        cls._prev_env = os.environ.get("PHOTOCLEANER_DATA_DIR")
        os.environ["PHOTOCLEANER_DATA_DIR"] = str(cls.base)
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        if "app" in sys.modules:
            cls.app_mod = importlib.reload(sys.modules["app"])
        else:
            cls.app_mod = importlib.import_module("app")

    @classmethod
    def tearDownClass(cls):
        if cls._prev_env is None:
            os.environ.pop("PHOTOCLEANER_DATA_DIR", None)
        else:
            os.environ["PHOTOCLEANER_DATA_DIR"] = cls._prev_env
        cls.tmp.cleanup()

    def setUp(self):
        # Reset mutable state files before each test
        dc = self.fx["dc_dir"]
        for name in ("shields.json", "decisions.json", "deleted_log.json"):
            p = dc / name
            if p.exists():
                p.unlink()

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, bytes, dict]:
        return _asgi_request(self.app_mod.app, method, path, body)

    def _json(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        status, data, _ = self._req(method, path, body)
        return status, json.loads(data.decode("utf-8"))

    def test_pages_and_media_endpoints_and_path_traversal(self):
        for route in ("/", "/events", "/declutter"):
            status, body, _ = self._req("GET", route)
            self.assertEqual(status, 200, f"{route} returned {status}")
            self.assertGreater(len(body), 100)

        # Valid thumb & avatar
        status, img_bytes, _ = self._req("GET", "/dthumb/s/dup-orig-0001")
        self.assertEqual(status, 200)
        self.assertTrue(img_bytes.startswith(b"\xff\xd8"))

        status, av_bytes, _ = self._req("GET", "/davatar/p_ming")
        self.assertEqual(status, 200)
        self.assertTrue(av_bytes.startswith(b"\xff\xd8"))

        # Path traversal blocked with 404
        for bad_path in (
            "/dthumb/s/..%2F..%2Fapp.py",
            "/dthumb/l/nonexistent-uuid",
            "/davatar/..",
            "/davatar/..%2F..%2Fapp.py",
        ):
            status, _, _ = self._req("GET", bad_path)
            self.assertEqual(status, 404, f"expected 404 for {bad_path}, got {status}")

    def test_overview_items_and_stacks(self):
        status, ov = self._json("GET", "/api/declutter/overview")
        self.assertEqual(status, 200)
        self.assertTrue(ov["ready"])
        self.assertEqual(ov["mode"], "vision")
        self.assertEqual(len(ov["buckets"]), 8)
        self.assertEqual(ov["stats"]["total_active"], self.fx["total_items"])

        # space_hogs_videos matches big video
        status, vids = self._json("GET", "/api/declutter/items?bucket=space_hogs_videos")
        self.assertEqual(status, 200)
        self.assertEqual(vids["total_matched"], 1)
        self.assertEqual(vids["items"][0]["uuid"], "video-big-0001")

        status, stacks = self._json("GET", "/api/declutter/stacks")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(stacks["total_stacks"], 4)

    def test_shield_precedence_and_auto_rescue(self):
        # Stage trash on items BEFORE shielding them
        st, dec = self._json("POST", "/api/declutter/decision", {
            "uuids": ["mem-grad-0001", "mem-grad-0002", "mem-beach-0001", "filler-desk-0001"],
            "status": "trash",
        })
        self.assertEqual(st, 200)
        self.assertEqual(dec["updated"], 4)

        # Turn ON person + topic + date-range + keyword shields
        st, sh = self._json("POST", "/api/declutter/shields", {
            "protected_person_uuids": ["p_ming"],
            "protected_topics": ["畢業典禮"],
            "protected_date_ranges": [{"start": "2025-10-01", "end": "2025-10-10", "label": "墾丁行"}],
            "protected_keywords": ["desk"],
        })
        self.assertEqual(st, 200)
        self.assertEqual(sh["auto_rescued_from_trash"], 4)

        # Trying to trash each newly shielded item MUST be blocked
        st, dec2 = self._json("POST", "/api/declutter/decision", {
            "uuids": ["mem-grad-0001", "mem-grad-0002", "mem-beach-0001", "filler-desk-0001"],
            "status": "trash",
        })
        self.assertEqual(st, 200)
        self.assertEqual(dec2["updated"], 0)
        self.assertEqual(len(dec2["skipped_shielded"]), 4)

    def test_stacks_apply_auto_respects_allow_dedupe_and_always_protects_favorite(self):
        # Case A: allow_dedupe_on_shielded = True, protect_person p_ming
        st, _ = self._json("POST", "/api/declutter/shields", {
            "protect_favorites": True,
            "protected_person_uuids": ["p_ming"],
            "allow_dedupe_on_shielded": True,
        })
        self.assertEqual(st, 200)

        st, res_a = self._json("POST", "/api/declutter/stacks/apply_auto", {})
        self.assertEqual(st, 200)
        decisions_a = json.loads((self.fx["dc_dir"] / "decisions.json").read_text(encoding="utf-8"))

        # Favorite shot in fav_stack MUST NEVER be trashed even when allow_dedupe_on_shielded=True
        self.assertNotEqual(decisions_a.get("fav-stack-0001-fav", {}).get("status"), "trash")
        # Non-favorite blurry retakes of protected person p_ming CAN be trashed when allow_dedupe_on_shielded=True
        self.assertEqual(decisions_a.get("ming-burst-0002-blur", {}).get("status"), "trash")
        self.assertEqual(decisions_a.get("ming-burst-0003-blur", {}).get("status"), "trash")
        # Best shot of ming burst is kept
        self.assertNotEqual(decisions_a.get("ming-burst-0001-best", {}).get("status"), "trash")

        # Reset decisions & switch allow_dedupe_on_shielded = False
        (self.fx["dc_dir"] / "decisions.json").unlink()
        st, _ = self._json("POST", "/api/declutter/shields", {
            "protect_favorites": True,
            "protected_person_uuids": ["p_ming"],
            "allow_dedupe_on_shielded": False,
        })
        self.assertEqual(st, 200)

        st, res_b = self._json("POST", "/api/declutter/stacks/apply_auto", {})
        self.assertEqual(st, 200)
        decisions_b = json.loads((self.fx["dc_dir"] / "decisions.json").read_text(encoding="utf-8"))

        # With allow_dedupe_on_shielded=False, p_ming retakes MUST be skipped (protected)
        self.assertNotEqual(decisions_b.get("ming-burst-0002-blur", {}).get("status"), "trash")
        self.assertNotEqual(decisions_b.get("ming-burst-0003-blur", {}).get("status"), "trash")
        self.assertNotEqual(decisions_b.get("fav-stack-0001-fav", {}).get("status"), "trash")
        # Unshielded exact dup copy IS still trashed
        self.assertEqual(decisions_b.get("dup-copy-0002", {}).get("status"), "trash")

    def test_commit_delete_dry_run_and_mocked_execution(self):
        targets = ["pocket-black-0001", "pocket-blur-0003", "util-receipt-0001"]
        st, dec = self._json("POST", "/api/declutter/decision", {"uuids": targets, "status": "trash"})
        self.assertEqual(st, 200)
        self.assertEqual(dec["updated"], 3)

        # Dry run must NOT call run_helper
        with mock.patch.object(self.app_mod, "run_helper") as mocked:
            st, dry = self._json("POST", "/api/declutter/commit_delete", {"from_trash": True, "dry_run": True})
            self.assertEqual(st, 200)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["count"], 3)
            self.assertEqual(dry["shielded_blocked"], 0)
            self.assertIn("failed_blurry", dry["by_bucket"])
            self.assertIn("ephemeral_utility", dry["by_bucket"])
            mocked.assert_not_called()

        # Real commit_delete with mocked run_helper
        def fake_helper(payload):
            return {"ok": True, "deleted": len(payload["uuids"])}

        with mock.patch.object(self.app_mod, "run_helper", side_effect=fake_helper) as mocked:
            st, real = self._json("POST", "/api/declutter/commit_delete", {"from_trash": True, "dry_run": False})
            self.assertEqual(st, 200)
            self.assertEqual(real["deleted_count"], 3)
            mocked.assert_called_once()

        # Verify deleted_log.json, decisions.json cleaned, overview updated
        dlog = json.loads((self.fx["dc_dir"] / "deleted_log.json").read_text(encoding="utf-8"))
        self.assertEqual(set(dlog), set(targets))

        decs = json.loads((self.fx["dc_dir"] / "decisions.json").read_text(encoding="utf-8"))
        for u in targets:
            self.assertNotIn(u, decs)

        _, ov = self._json("GET", "/api/declutter/overview")
        self.assertEqual(ov["stats"]["total_active"], self.fx["total_items"] - 3)
        self.assertEqual(ov["stats"]["deleted_count"], 3)
        self.assertEqual(ov["stats"]["trash_count"], 0)


if __name__ == "__main__":
    unittest.main()
