#!/usr/bin/env python3
"""Generate an animated floating Minecraft avatar SVG with base64 PNG embedding."""

from __future__ import annotations

import argparse
import base64
import io
import struct
import urllib.error
import urllib.request
import zlib
from pathlib import Path

# Set your real Minecraft Java username here, or place a local skin at skin.png.
MC_USERNAME = "abdzki"

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "assets" / "mc-avatar.svg"
DEFAULT_SKIN_CANDIDATES = (ROOT / "skin.png", ROOT / "assets" / "skin.png")


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _encode_rgba_png(width: int, height: int, pixels: list[list[tuple[int, int, int, int]]]) -> bytes:
    raw = bytearray()
    for row in pixels:
        raw.append(0)
        for r, g, b, a in row:
            raw.extend((r, g, b, a))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )


def build_placeholder_png(scale: int = 8) -> bytes:
    """Create a 16x32 pixel-art purple space astronaut placeholder as PNG bytes."""
    palette = {
        ".": (0, 0, 0, 0),
        "H": (26, 30, 58, 255),
        "M": (42, 48, 86, 255),
        "V": (160, 32, 240, 255),
        "C": (34, 211, 238, 255),
        "W": (241, 245, 249, 255),
        "P": (124, 58, 237, 255),
        "D": (17, 22, 43, 255),
        "B": (76, 29, 149, 255),
    }
    sprite = [
        "....HHHHHHHH....",
        "....HMMMMMMH....",
        "....HMWWWWWH....",
        "....HMVVVVVH....",
        "....HMVCCVVH....",
        "....HMVVVVVH....",
        "....HMMMMMMH....",
        "....HHHHHHHH....",
        "PPPPPPPPPPPPPPPP",
        "PMMMHDDDDDDHMMMP",
        "PMMMHDWPPWDHMMMP",
        "PMMMHDPCCPDHMMMP",
        "PMMMHDPPPPDHMMMP",
        "PBBBHDDDDDDHBBBP",
        "PBBBHMMMMMMHBBBP",
        "PBBBHDDDDDDHBBBP",
        "PBBBHMMMMMMHBBBP",
        "PMMMHDDDDDDHMMMP",
        "PMMMHDDDDDDHMMMP",
        "....HHHHHHHH....",
        "....HMMMMMMH....",
        "....HMD..DMH....",
        "....HMD..DMH....",
        "....HMD..DMH....",
        "....HPD..DPH....",
        "....HPD..DPH....",
        "....HMD..DMH....",
        "....HMD..DMH....",
        "....HBB..BBH....",
        "....HBB..BBH....",
        "....HDD..DDH....",
        "....HDD..DDH....",
    ]
    h = len(sprite)
    w = len(sprite[0])
    pixels: list[list[tuple[int, int, int, int]]] = []
    for y in range(h):
        row = []
        for x in range(w):
            color = palette[sprite[y][x]]
            row.extend([color] * scale)
        for _ in range(scale):
            pixels.append(row)
    return _encode_rgba_png(w * scale, h * scale, pixels)


def render_skin_sheet_if_possible(png_bytes: bytes) -> bytes:
    """If Pillow is installed and input is a 64x64 or 64x32 MC skin sheet, render front sprite."""
    try:
        from PIL import Image
    except ImportError:
        return png_bytes

    img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    if img.size not in ((64, 64), (64, 32)):
        return png_bytes

    canvas = Image.new("RGBA", (16, 32), (0, 0, 0, 0))
    # Base layers: head, body, right arm, right leg, left arm, left leg
    canvas.paste(img.crop((8, 8, 16, 16)), (4, 0))
    canvas.paste(img.crop((20, 20, 28, 32)), (4, 8))
    canvas.paste(img.crop((44, 20, 48, 32)), (0, 8))
    canvas.paste(img.crop((4, 20, 8, 32)), (4, 20))
    if img.size == (64, 64):
        canvas.paste(img.crop((36, 52, 40, 64)), (12, 8))
        canvas.paste(img.crop((20, 52, 24, 64)), (8, 20))
        overlays = [
            ((40, 8, 48, 16), (4, 0)),
            ((20, 36, 28, 48), (4, 8)),
            ((44, 36, 48, 48), (0, 8)),
            ((52, 52, 56, 64), (12, 8)),
            ((4, 36, 8, 48), (4, 20)),
            ((4, 52, 8, 64), (8, 20)),
        ]
        for crop_box, dest in overlays:
            part = img.crop(crop_box)
            canvas.alpha_composite(part, dest)
    else:
        canvas.paste(img.crop((44, 20, 48, 32)).transpose(Image.FLIP_LEFT_RIGHT), (12, 8))
        canvas.paste(img.crop((4, 20, 8, 32)).transpose(Image.FLIP_LEFT_RIGHT), (8, 20))
        canvas.alpha_composite(img.crop((40, 8, 48, 16)), (4, 0))

    scaled = canvas.resize((128, 256), Image.Resampling.NEAREST)
    buf = io.BytesIO()
    scaled.save(buf, format="PNG")
    return buf.getvalue()


def fetch_mc_png(username: str) -> bytes:
    urls = [
        f"https://mc-heads.net/body/{username}/240",
        f"https://mc-heads.net/avatar/{username}/180",
    ]
    last_err: Exception | None = None
    for url in urls:
        req = urllib.request.Request(url, headers={"User-Agent": "1AbidD-profile-generator"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read()
                if data.startswith(b"\x89PNG"):
                    return data
        except (urllib.error.URLError, TimeoutError) as err:
            last_err = err
    raise RuntimeError(f"Could not fetch Minecraft render for '{username}': {last_err}")


def load_avatar_png(username: str, skin_path: Path | None) -> tuple[bytes, str]:
    if skin_path is not None:
        if not skin_path.is_file():
            raise FileNotFoundError(f"Local skin file not found: {skin_path}")
        return render_skin_sheet_if_possible(skin_path.read_bytes()), f"SKIN // {skin_path.name.upper()}"

    if username and username != "CHANGE_ME":
        return fetch_mc_png(username), f"UNIT // {username.upper()}"

    for candidate in DEFAULT_SKIN_CANDIDATES:
        if candidate.is_file():
            return render_skin_sheet_if_possible(candidate.read_bytes()), f"SKIN // {candidate.name.upper()}"

    return build_placeholder_png(), "SKIN PLACEHOLDER // CHANGE_ME"


def build_mc_svg(png_bytes: bytes, status_label: str, pixelated: bool = False) -> str:
    b64 = base64.b64encode(png_bytes).decode("ascii")
    data_uri = f"data:image/png;base64,{b64}"
    safe_label = (
        status_label.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    img_style = ' style="image-rendering:pixelated"' if pixelated else ""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 252 286" width="252" height="286" role="img" aria-label="Floating Minecraft character avatar">
  <defs>
    <linearGradient id="mcBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#05070c"/>
      <stop offset="65%" stop-color="#080d18"/>
      <stop offset="100%" stop-color="#0e1628"/>
    </linearGradient>
    <radialGradient id="mcAura" cx="50%" cy="49%" r="48%">
      <stop offset="0%" stop-color="#f59e0b" stop-opacity="0.26"/>
      <stop offset="52%" stop-color="#b45309" stop-opacity="0.1"/>
      <stop offset="100%" stop-color="#05070c" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="mcBorder" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#1c2538"/>
      <stop offset="65%" stop-color="#25324a"/>
      <stop offset="100%" stop-color="#b45309" stop-opacity="0.65"/>
    </linearGradient>
    <clipPath id="mcClip">
      <rect x="0.5" y="0.5" width="235" height="285" rx="12"/>
    </clipPath>
  </defs>
  <style>
    .mc-float {{ animation: mcFloat 4.8s ease-in-out infinite; }}
    .mc-shadow {{ animation: shadowPulse 4.8s ease-in-out infinite; transform-origin: 118px 236px; }}
    @keyframes mcFloat {{
      0%, 100% {{ transform: translateY(0px); }}
      50% {{ transform: translateY(-7px); }}
    }}
    @keyframes shadowPulse {{
      0%, 100% {{ opacity: 0.42; transform: scaleX(1); }}
      50% {{ opacity: 0.2; transform: scaleX(0.8); }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .mc-float, .mc-shadow {{ animation: none; }}
    }}
  </style>

  <g clip-path="url(#mcClip)">
    <rect width="236" height="286" fill="url(#mcBg)"/>

    <!-- Subtle astronomical reticle arc behind avatar (identity motif) -->
    <circle cx="118" cy="140" r="82" fill="none" stroke="#1e293b" stroke-width="0.75" stroke-dasharray="3 6" opacity="0.65"/>
    <circle cx="118" cy="140" r="108" fill="none" stroke="#1e293b" stroke-width="0.6" opacity="0.35"/>

    <!-- Quiet background starfield -->
    <g fill="#cbd5e1">
      <circle cx="28" cy="54" r="0.9" opacity="0.55"/>
      <circle cx="204" cy="62" r="1.05" fill="#fde68a" opacity="0.7"/>
      <circle cx="44" cy="212" r="0.85" opacity="0.45"/>
      <circle cx="192" cy="198" r="1" fill="#7dd3fc" opacity="0.6"/>
      <circle cx="182" cy="96" r="0.75" opacity="0.45"/>
      <circle cx="52" cy="108" r="0.8" fill="#e0f2fe" opacity="0.5"/>
    </g>

    <ellipse cx="118" cy="140" rx="84" ry="86" fill="url(#mcAura)"/>
    <ellipse class="mc-shadow" cx="118" cy="236" rx="40" ry="7" fill="#f59e0b" opacity="0.34"/>

    <g class="mc-float">
      <image x="64" y="42" width="108" height="190" preserveAspectRatio="xMidYMid meet"{img_style} href="{data_uri}"/>
    </g>

    <g font-family="ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace" font-size="9.5" letter-spacing="1.2">
      <polygon points="20,17 23.5,20.5 20,24 16.5,20.5" fill="#f59e0b"/>
      <text x="30" y="24" fill="#94a3b8">CREW // AVATAR</text>
      <line x1="18" y1="254" x2="218" y2="254" stroke="#1c2538" stroke-width="1"/>
      <text x="118" y="272" text-anchor="middle" fill="#fde68a" font-weight="600">{safe_label}</text>
    </g>
  </g>

  <rect x="0.5" y="0.5" width="235" height="285" rx="12" fill="none" stroke="url(#mcBorder)" stroke-width="1.2"/>
</svg>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate animated Minecraft avatar SVG.")
    parser.add_argument("--username", default=MC_USERNAME, help="Minecraft Java username (default: MC_USERNAME)")
    parser.add_argument("--skin", type=Path, default=None, help="Path to a local skin PNG or avatar PNG")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output SVG path")
    args = parser.parse_args()

    png_bytes, status_label = load_avatar_png(args.username, args.skin)
    svg = build_mc_svg(png_bytes, status_label, pixelated=status_label.startswith("SKIN"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(svg, encoding="utf-8")
    print(f"Wrote {args.output} ({len(svg.encode('utf-8'))} bytes) [{status_label}]")


if __name__ == "__main__":
    main()
