"""
Telegram Bot notification helper for mobile-first review and 1-tap publishing.
Uses only Python stdlib + TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from env vars.
Never writes or logs any token.
"""

import json
import os
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional


def _api_url(token: str, method: str) -> str:
    return f"https://api.telegram.org/bot{token}/{method}"


def _post_json(token: str, method: str, payload: Dict[str, Any]) -> bool:
    req = urllib.request.Request(
        _api_url(token, method),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status == 200
    except urllib.error.HTTPError as e:
        print(f"Telegram {method} HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:200]}")
        return False


def _post_multipart(token: str, method: str, fields: Dict[str, str], file_field: str, file_path: str, mime: str) -> bool:
    boundary = f"----DataFusionX{uuid.uuid4().hex}"
    body = bytearray()

    for k, v in fields.items():
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode("utf-8"))
        body.extend(v.encode("utf-8"))
        body.extend(b"\r\n")

    fname = os.path.basename(file_path)
    with open(file_path, "rb") as f:
        fdata = f.read()

    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(f'Content-Disposition: form-data; name="{file_field}"; filename="{fname}"\r\n'.encode("utf-8"))
    body.extend(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
    body.extend(fdata)
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))

    req = urllib.request.Request(
        _api_url(token, method),
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            return resp.status == 200
    except urllib.error.HTTPError as e:
        print(f"Telegram {method} HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:200]}")
        return False


def _send_chunks(token: str, chat_id: str, text: str, header: str = "") -> None:
    full = f"{header}\n\n{text}".strip() if header else text.strip()
    limit = 3900
    while full:
        chunk = full[:limit]
        if len(full) > limit and "\n" in chunk:
            cut = chunk.rfind("\n")
            chunk = full[:cut]
        _post_json(token, "sendMessage", {"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True})
        full = full[len(chunk):].lstrip("\n")


def notify_telegram_drop(
    topic: dict,
    stats: dict,
    draft_dir: str,
    cover_path: str,
    csv_gh_url: str,
    devto_url: Optional[str] = None,
) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False

    n = stats.get("total_records", 0)
    caption_lines = [
        f"New Data Drop Ready: {topic['actor_name']}",
        f"Niche: {n} {topic['niche_label']}",
    ]
    if "slow_30m_plus_pct" in stats:
        caption_lines.append(f"Key stat: {stats['slow_30m_plus_pct']}% took 30+ min to reply")
    elif "with_email_pct" in stats:
        caption_lines.append(f"Key stat: {stats['with_email_pct']}% public emails found")
    if devto_url:
        caption_lines.append(f"Dev.to: {devto_url}")
        caption_lines.append("For Medium: tap the URL below to copy, then tap 1-Click Medium Import.")
    else:
        caption_lines.append("Dev.to draft/live not triggered on this run.")

    buttons: List[List[Dict[str, str]]] = []
    row1 = []
    if devto_url:
        row1.append({"text": "Open Dev.to Post", "url": devto_url})
    row1.append({"text": "1-Click Medium Import", "url": "https://medium.com/p/import"})
    buttons.append(row1)
    buttons.append([
        {"text": "Open Hashnode", "url": "https://datafusionx.hashnode.dev"},
        {"text": "25-Row Sample CSV", "url": csv_gh_url},
    ])

    reply_markup = json.dumps({"inline_keyboard": buttons})

    ok = False
    if cover_path and os.path.exists(cover_path) and cover_path.endswith(".png"):
        ok = _post_multipart(
            token,
            "sendPhoto",
            {
                "chat_id": chat_id,
                "caption": "\n".join(caption_lines)[:1000],
                "reply_markup": reply_markup,
            },
            "photo",
            cover_path,
            "image/png",
        )
    else:
        ok = _post_json(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "\n".join(caption_lines),
                "reply_markup": {"inline_keyboard": buttons},
            },
        )
    if not ok:
        print("WARN: Telegram delivery failed. Check TELEGRAM_CHAT_ID (must be your personal numeric ID from @userinfobot, not the bot ID) and make sure you tapped START on your bot.")
        return False

    # Tap-to-copy Dev.to URL for Medium Import
    if devto_url:
        _post_json(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "text": f"<b>Tap to copy Dev.to URL for Medium Import:</b>\n<code>{devto_url}</code>",
            },
        )

    # Reddit Part 1 & Part 2 as separate clean tap-to-copy messages
    reddit_path = os.path.join(draft_dir, "reddit_post.md")
    if os.path.exists(reddit_path):
        with open(reddit_path, "r", encoding="utf-8") as f:
            raw_reddit = f.read()
        if "## Part 2:" in raw_reddit:
            p1, p2 = raw_reddit.split("## Part 2:", 1)
            _send_chunks(token, chat_id, p1.strip(), "REDDIT PART 1 (0 links - copy & post):")
            _send_chunks(token, chat_id, "## Part 2:" + p2.strip(), "REDDIT PART 2 (reply in comments):")
        else:
            _send_chunks(token, chat_id, raw_reddit, "REDDIT DRAFT:")

    # LinkedIn + X message
    li_path = os.path.join(draft_dir, "linkedin_x_post.md")
    if os.path.exists(li_path):
        with open(li_path, "r", encoding="utf-8") as f:
            _send_chunks(token, chat_id, f.read(), "LINKEDIN + X DRAFT:")

    # Attach complete hashnode_ready.md as a tap-to-open document
    hn_path = os.path.join(draft_dir, "hashnode_ready.md")
    if os.path.exists(hn_path):
        _post_multipart(
            token,
            "sendDocument",
            {
                "chat_id": chat_id,
                "caption": "Hashnode Ready Package (Title, Subtitle, Tags, Canonical URL, SEO Meta & Body). Upload the cover photo sent above.",
            },
            "document",
            hn_path,
            "text/markdown",
        )

    print("Sent Telegram mobile package successfully.")
    return True
