"""Bright Nexus brand profile management and default SVG/PNG logo assets."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DEFAULT_LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 210 74" width="210" height="74">
  <defs>
    <linearGradient id="bnGold1" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#f7c844"/>
      <stop offset="100%" stop-color="#e58e1a"/>
    </linearGradient>
    <linearGradient id="bnGold2" x1="0%" y1="100%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#f3b633"/>
      <stop offset="100%" stop-color="#fae078"/>
    </linearGradient>
  </defs>
  <!-- Stylized twin wave ribbon icon -->
  <path d="M46 24 C60 8, 76 8, 92 22 C104 32, 114 32, 126 18 C118 8, 102 6, 88 18 C75 29, 62 29, 46 24 Z" fill="url(#bnGold1)"/>
  <path d="M58 32 C72 16, 90 16, 106 30 C118 40, 132 39, 150 22 C139 10, 122 9, 106 23 C92 35, 76 36, 58 32 Z" fill="url(#bnGold2)" opacity="0.92"/>
  <path d="M98 15 C110 5, 126 4, 144 17 C130 14, 116 17, 104 26 Z" fill="#f5b324"/>
  <!-- Wordmark -->
  <text x="105" y="58" text-anchor="middle" font-family="Segoe UI, Arial, Helvetica, sans-serif" font-size="23" font-weight="700" fill="#1e3c72" letter-spacing="0.2">Bright Nexus</text>
</svg>
"""


@dataclass
class BrandProfile:
    classification: str = "CONFIDENTIAL"
    company_short: str = "Bright Nexus"
    company_legal: str = "BRIGHT NEXUS SDN. BHD."
    company_reg: str = ""
    address: str = ""
    phone: str = ""
    fax: str = ""
    email: str = ""
    website: str = "www.brightnexus.com"
    closing_note: str = "The meeting adjourned at {end_time} with a note of thanks to all attendees."
    custom_logo_filename: str = ""

    @classmethod
    def from_env(cls) -> "BrandProfile":
        return cls(
            classification=os.getenv("BN_CLASSIFICATION", "CONFIDENTIAL"),
            company_short=os.getenv("BN_COMPANY_SHORT", "Bright Nexus"),
            company_legal=os.getenv("BN_COMPANY_LEGAL", "BRIGHT NEXUS SDN. BHD."),
            company_reg=os.getenv("BN_COMPANY_REG", ""),
            address=os.getenv("BN_ADDRESS", ""),
            phone=os.getenv("BN_PHONE", ""),
            fax=os.getenv("BN_FAX", ""),
            email=os.getenv("BN_EMAIL", ""),
            website=os.getenv("BN_WEBSITE", "www.brightnexus.com"),
            closing_note=os.getenv(
                "BN_CLOSING_NOTE",
                "The meeting adjourned at {end_time} with a note of thanks to all attendees.",
            ),
        )


def load_brand_profile(brand_dir: Path) -> BrandProfile:
    cfg_path = brand_dir / "brand.json"
    base = BrandProfile.from_env()
    if cfg_path.is_file():
        try:
            raw: dict[str, Any] = json.loads(cfg_path.read_text(encoding="utf-8"))
            merged = asdict(base)
            for k, v in raw.items():
                if k in merged and isinstance(v, str):
                    merged[k] = v
            return BrandProfile(**merged)
        except Exception:
            return base
    return base


def save_brand_profile(brand_dir: Path, profile: BrandProfile) -> Path:
    brand_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = brand_dir / "brand.json"
    cfg_path.write_text(json.dumps(asdict(profile), indent=2, ensure_ascii=False), encoding="utf-8")
    return cfg_path


def get_logo_path(brand_dir: Path, profile: BrandProfile) -> Path | None:
    if profile.custom_logo_filename:
        candidate = (brand_dir / Path(profile.custom_logo_filename).name).resolve()
        if candidate.is_file() and candidate.parent == brand_dir.resolve():
            return candidate
    for default_name in ("logo.png", "logo.jpg", "logo.jpeg", "logo.svg"):
        candidate = brand_dir / default_name
        if candidate.is_file():
            return candidate
    return None


def get_logo_data_uri(brand_dir: Path, profile: BrandProfile) -> str:
    """Return a data URI for HTML/print embedding (custom raster/SVG logo or built-in Bright Nexus SVG)."""
    logo_path = get_logo_path(brand_dir, profile)
    if logo_path is not None:
        ext = logo_path.suffix.lower()
        mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".svg": "image/svg+xml",
        }.get(ext, "image/png")
        b64 = base64.b64encode(logo_path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"

    b64 = base64.b64encode(DEFAULT_LOGO_SVG.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def generate_default_logo_png(target_path: Path) -> Path | None:
    """Render a clean PNG version of the Bright Nexus logo via Pillow for DOCX embedding."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None

    w, h = 420, 148
    img = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)

    # Twin stylized golden ribbon waves
    draw.polygon([(95, 50), (145, 20), (190, 48), (242, 22), (218, 44), (186, 62), (142, 34)], fill=(235, 160, 32, 255))
    draw.polygon([(122, 66), (176, 34), (222, 62), (294, 24), (264, 52), (218, 76), (172, 48)], fill=(247, 200, 68, 235))
    draw.polygon([(195, 32), (246, 12), (288, 34), (248, 30), (212, 46)], fill=(245, 179, 36, 255))

    # Wordmark
    font = None
    for font_name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(font_name, 42)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()

    text = "Bright Nexus"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    draw.text(((w - tw) / 2, 86), text, fill=(30, 60, 114, 255), font=font)

    target_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(target_path, format="PNG")
    return target_path
