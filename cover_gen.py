"""
Generates a crisp 1200x630 dark DataFusionX-styled OG / cover image
for Hashnode, Dev.to, and LinkedIn posts directly from real dataset stats.
Uses Pillow when available (PNG), and always saves a clean SVG fallback.
"""

import html
import os
import textwrap
from typing import List, Tuple


def _pick_top_cards(stats: dict) -> List[Tuple[str, str]]:
    cards: List[Tuple[str, str]] = []
    n = stats.get("total_records", 0)
    cards.append((str(n), "RECORDS ANALYZED"))
    if "slow_30m_plus_pct" in stats:
        cards.append((f"{stats['slow_30m_plus_pct']}%", "REPLIED IN 30+ MIN"))
    elif "with_email_pct" in stats:
        cards.append((f"{stats['with_email_pct']}%", "PUBLIC EMAILS"))
    if "missing_live_chat_pct" in stats:
        cards.append((f"{stats['missing_live_chat_pct']}%", "NO LIVE CHAT"))
    elif "top_pros_pct" in stats:
        cards.append((f"{stats['top_pros_pct']}%", "TOP PRO BADGE"))
    elif "median_hires" in stats:
        cards.append((f"{stats['median_hires']:,}", "MEDIAN HIRES"))
    elif "with_phone_pct" in stats:
        cards.append((f"{stats['with_phone_pct']}%", "PHONE COVERAGE"))
    return cards[:3]


def _write_svg(out_svg: str, title: str, subtitle: str, actor_id: str, cards: List[Tuple[str, str]]) -> str:
    wrapped = textwrap.wrap(title, width=36)[:3]
    title_tspans = "".join(
        f'<text x="72" y="{175 + i * 58}" fill="#f8fafc" font-family="Inter, -apple-system, sans-serif" font-size="44" font-weight="700">{html.escape(line)}</text>'
        for i, line in enumerate(wrapped)
    )
    card_boxes = []
    for idx, (val, lbl) in enumerate(cards):
        x = 72 + idx * 362
        card_boxes.append(
            f'<rect x="{x}" y="385" width="332" height="140" rx="16" fill="#0f172a" stroke="#1e293b" stroke-width="2"/>'
            f'<text x="{x + 28}" y="455" fill="#38bdf8" font-family="monospace" font-size="44" font-weight="700">{html.escape(val)}</text>'
            f'<text x="{x + 28}" y="495" fill="#94a3b8" font-family="monospace" font-size="16" font-weight="600">{html.escape(lbl)}</text>'
        )
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#020617"/>
      <stop offset="100%" stop-color="#0b132b"/>
    </linearGradient>
    <linearGradient id="accent" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#0ea5e9"/>
      <stop offset="100%" stop-color="#f97316"/>
    </linearGradient>
  </defs>
  <rect width="1200" height="630" fill="url(#bg)"/>
  <rect x="0" y="0" width="1200" height="8" fill="url(#accent)"/>
  <rect x="72" y="58" width="280" height="36" rx="18" fill="#0f172a" stroke="#334155" stroke-width="1.5"/>
  <text x="92" y="81" fill="#38bdf8" font-family="monospace" font-size="16" font-weight="700">DATAFUSIONX · BENCHMARK</text>
  {title_tspans}
  <text x="72" y="348" fill="#94a3b8" font-family="Inter, -apple-system, sans-serif" font-size="22">{html.escape(subtitle[:92])}</text>
  {''.join(card_boxes)}
  <text x="72" y="582" fill="#64748b" font-family="monospace" font-size="18">apify.com/{html.escape(actor_id)}</text>
  <text x="900" y="582" fill="#94a3b8" font-family="monospace" font-size="18">manojkarki2020.com.np</text>
</svg>
"""
    with open(out_svg, "w", encoding="utf-8") as f:
        f.write(svg)
    return out_svg


def generate_cover_image(out_dir: str, title: str, subtitle: str, actor_id: str, stats: dict) -> str:
    cards = _pick_top_cards(stats)
    svg_path = os.path.join(out_dir, "cover_1200x630.svg")
    _write_svg(svg_path, title, subtitle, actor_id, cards)

    png_path = os.path.join(out_dir, "cover_1200x630.png")
    try:
        from PIL import Image, ImageDraw, ImageFont

        img = Image.new("RGB", (1200, 630), (7, 13, 28))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, 1200, 8], fill=(14, 165, 233))
        draw.rectangle([600, 0, 1200, 8], fill=(249, 115, 22))

        def load_font(size: int):
            for candidate in [
                "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                "/System/Library/Fonts/Helvetica.ttc",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            ]:
                if os.path.exists(candidate):
                    try:
                        return ImageFont.truetype(candidate, size)
                    except Exception:
                        pass
            return ImageFont.load_default()

        f_badge = load_font(18)
        f_title = load_font(42)
        f_sub = load_font(22)
        f_num = load_font(44)
        f_lbl = load_font(16)
        f_foot = load_font(18)

        draw.rounded_rectangle([72, 54, 392, 92], radius=18, fill=(15, 23, 42), outline=(51, 65, 85), width=2)
        draw.text((92, 64), "DATAFUSIONX · BENCHMARK", fill=(56, 189, 248), font=f_badge)

        for i, line in enumerate(textwrap.wrap(title, width=38)[:3]):
            draw.text((72, 132 + i * 54), line, fill=(248, 250, 252), font=f_title)

        draw.text((72, 318), subtitle[:88], fill=(148, 163, 184), font=f_sub)

        for idx, (val, lbl) in enumerate(cards):
            x = 72 + idx * 362
            draw.rounded_rectangle([x, 385, x + 332, 525], radius=16, fill=(15, 23, 42), outline=(30, 41, 59), width=2)
            draw.text((x + 28, 412), val, fill=(56, 189, 248), font=f_num)
            draw.text((x + 28, 475), lbl, fill=(148, 163, 184), font=f_lbl)

        draw.text((72, 568), f"apify.com/{actor_id}", fill=(100, 116, 139), font=f_foot)
        draw.text((885, 568), "manojkarki2020.com.np", fill=(148, 163, 184), font=f_foot)
        img.save(png_path, "PNG")
        return png_path
    except Exception:
        return svg_path
