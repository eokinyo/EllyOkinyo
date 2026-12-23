#!/usr/bin/env python3
"""Generate crisp 1200x630 editorial OG cards for ellyokinyo.com.

Generates:
  - og/debt-clock.png
  - og/writing/<slug>.png for every article in writing/index.json

Palette matches ellyokinyo.com (Gruvbox dark, IBM Plex Mono/Serif, no hyphenation).
"""
import json
import os
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
W, H = 1200, 630

BG = (29, 32, 33)         # #1d2021
BG_SOFT = (40, 40, 40)    # #282828
CREAM = (251, 241, 199)   # #fbf1c7
TEXT = (168, 153, 132)    # #a89984
MUTED = (148, 134, 118)   # #948676
OLIVE = (184, 187, 38)    # #b8bb26
ORANGE = (254, 128, 25)   # #fe8019
YELLOW = (250, 189, 47)   # #fabd2f
LINE = (140, 42, 36)      # subtle Gruvbox red border
LINE_SOFT = (66, 62, 58)

FONT_MONO_BOLD = "/usr/share/fonts/truetype/sand-box/google/IBM Plex Mono/IBMPlexMono-Bold.ttf"
FONT_MONO_SEMI = "/usr/share/fonts/truetype/sand-box/google/IBM Plex Mono/IBMPlexMono-SemiBold.ttf"
FONT_MONO_REG = "/usr/share/fonts/truetype/sand-box/google/IBM Plex Mono/IBMPlexMono-Regular.ttf"
FONT_SERIF_BOLD = "/usr/share/fonts/truetype/sand-box/google/IBM Plex Serif/IBMPlexSerif-Bold.ttf"

def load_font(path, size, fallback="/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"):
    p = path if os.path.exists(path) else fallback
    return ImageFont.truetype(p, size)

def wrap_words(draw, text, font, max_width, max_lines=4):
    """Word wrap with zero hyphenation."""
    words = text.split()
    lines = []
    cur = []
    for w in words:
        trial = " ".join(cur + [w])
        bbox = draw.textbbox((0, 0), trial, font=font)
        if bbox[2] - bbox[0] <= max_width or not cur:
            cur.append(w)
        else:
            lines.append(" ".join(cur))
            cur = [w]
            if len(lines) == max_lines - 1:
                break
    if cur and len(lines) < max_lines:
        # Append remaining words cleanly if we broke early
        rem_idx = sum(len(l.split()) for l in lines)
        rest = words[rem_idx:]
        line = ""
        for idx, w in enumerate(rest):
            trial = (line + " " + w).strip()
            bbox = draw.textbbox((0, 0), trial, font=font)
            if bbox[2] - bbox[0] <= max_width:
                line = trial
            else:
                if line:
                    line = line.rstrip(".,;:") + "…"
                break
        if line:
            lines.append(line)
    return lines

def fmt_date(iso_date):
    try:
        dt = datetime.strptime(iso_date[:10], "%Y-%m-%d")
        return dt.strftime("%-d %b %Y")
    except Exception:
        return iso_date

def draw_base(kicker, title, subtitle, meta_left, meta_right, accent=OLIVE, pills=None):
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)

    # Outer frame & inner editorial card
    pad = 44
    draw.rounded_rectangle([pad, pad, W - pad, H - pad], radius=24, fill=BG_SOFT, outline=LINE, width=2)

    # Top accent bar inside card
    draw.rectangle([pad + 36, pad + 2, pad + 210, pad + 7], fill=accent)

    # Fonts
    f_kicker = load_font(FONT_MONO_SEMI, 20)
    f_brand = load_font(FONT_MONO_BOLD, 22)
    f_title = load_font(FONT_SERIF_BOLD, 50 if len(title) <= 56 else 44)
    f_sub = load_font(FONT_MONO_REG, 22)
    f_meta = load_font(FONT_MONO_SEMI, 19)
    f_pill = load_font(FONT_MONO_SEMI, 17)

    x0 = pad + 52
    x1 = W - pad - 52
    max_w = x1 - x0

    # Header row
    draw.text((x0, pad + 42), kicker.upper(), font=f_kicker, fill=ORANGE)
    brand_txt = "ELLY OKINYO"
    bb = draw.textbbox((0, 0), brand_txt, font=f_brand)
    draw.text((x1 - (bb[2] - bb[0]), pad + 40), brand_txt, font=f_brand, fill=CREAM)

    # Thin divider
    draw.line([(x0, pad + 88), (x1, pad + 88)], fill=LINE_SOFT, width=1)

    # Title
    t_lines = wrap_words(draw, title, f_title, max_w, max_lines=3)
    y = pad + 116
    line_h = 62 if len(title) <= 56 else 55
    for ln in t_lines:
        draw.text((x0, y), ln, font=f_title, fill=CREAM)
        y += line_h

    # Subtitle
    y += 18
    s_lines = wrap_words(draw, subtitle, f_sub, max_w, max_lines=3)
    for ln in s_lines:
        draw.text((x0, y), ln, font=f_sub, fill=TEXT)
        y += 33

    # Optional pills row (e.g. for Debt Clock)
    if pills:
        py = H - pad - 122
        px = x0
        for ptxt in pills:
            pb = draw.textbbox((0, 0), ptxt, font=f_pill)
            pw = (pb[2] - pb[0]) + 28
            ph = 34
            if px + pw > x1:
                break
            draw.rounded_rectangle([px, py, px + pw, py + ph], radius=17, fill=BG, outline=accent, width=1)
            draw.text((px + 14, py + 6), ptxt, font=f_pill, fill=CREAM)
            px += pw + 12

    # Footer bar inside card
    fy = H - pad - 68
    draw.line([(x0, fy - 18), (x1, fy - 18)], fill=LINE_SOFT, width=1)
    draw.text((x0, fy), meta_left, font=f_meta, fill=accent)
    rb = draw.textbbox((0, 0), meta_right, font=f_meta)
    draw.text((x1 - (rb[2] - rb[0]), fy), meta_right, font=f_meta, fill=MUTED)

    return img

def main():
    og_dir = ROOT / "og"
    art_dir = og_dir / "writing"
    art_dir.mkdir(parents=True, exist_ok=True)

    # 1. Debt Clock OG card
    dc_index = json.loads((ROOT / "debt-clock" / "data" / "index.json").read_text("utf-8"))
    dc_date = fmt_date(dc_index["generated_at"])
    n_countries = len(dc_index["countries"])
    dc_img = draw_base(
        kicker="Interactive Economics Tool",
        title="Sovereign Debt Clock",
        subtitle=f"Public and private debt for {n_countries} countries, moving between official figures with dated primary sources and historical sparklines.",
        meta_left=f"Data as of {dc_date} · IMF · Eurostat · OECD · ECB",
        meta_right="ellyokinyo.com/debt-clock/",
        accent=OLIVE,
        pills=["11 Countries", "Public & Private Debt", "Official Sources", "Compare View"],
    )
    dc_out = og_dir / "debt-clock.png"
    dc_img.save(dc_out, format="PNG", optimize=True)
    print(f"Wrote {dc_out.relative_to(ROOT)} ({dc_out.stat().st_size} bytes)")

    # 2. Per-article OG cards
    articles = json.loads((ROOT / "writing" / "index.json").read_text("utf-8"))
    for a in articles:
        slug = a["slug"]
        title = a["title"]
        desc = a["description"]
        date_str = fmt_date(a["date"])
        cat = (a.get("category") or "economics").title()
        img = draw_base(
            kicker=f"{cat} · Analysis",
            title=title,
            subtitle=desc,
            meta_left=f"Published {date_str} · Elly Okinyo",
            meta_right="ellyokinyo.com/writing/",
            accent=YELLOW,
        )
        out = art_dir / f"{slug}.png"
        img.save(out, format="PNG", optimize=True)
        print(f"Wrote {out.relative_to(ROOT)} ({out.stat().st_size} bytes)")

if __name__ == "__main__":
    main()
