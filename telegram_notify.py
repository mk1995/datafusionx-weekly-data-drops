"""
Telegram Bot notification helper for mobile-first review and 1-tap publishing.
Uses only Python stdlib + TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from env vars.
Never writes or logs any token.
"""

import json
import os
import re
import urllib.error
import urllib.parse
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


def _extract_social_parts(draft_dir: str, topic: dict) -> Dict[str, str]:
    out: Dict[str, str] = {}
    li_path = os.path.join(draft_dir, "linkedin_x_post.md")
    if os.path.exists(li_path):
        raw = open(li_path, "r", encoding="utf-8").read()
        parts = raw.split("---", 1)
        li_text = re.sub(r"^#\s*LinkedIn[^\n]*\n+", "", parts[0].strip()).strip()
        if li_text:
            out["linkedin_text"] = li_text
        if len(parts) > 1:
            x_sec = parts[1].strip()
            out["x_full"] = x_sec
            m = re.search(r"\*\*Post 1/3:\*\*\s*(.*?)(?=\*\*Post 2/3:\*\*|\Z)", x_sec, re.S)
            tweet1 = (m.group(1).strip() if m else x_sec.strip())[:270]
            if tweet1:
                out["x_intent"] = "https://x.com/intent/post?text=" + urllib.parse.quote(tweet1)
    return out


def notify_telegram_error(actor_name: str, detail: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False
    return _post_json(
        token,
        "sendMessage",
        {
            "chat_id": chat_id,
            "disable_web_page_preview": True,
            "text": f"Run stopped ({actor_name}):\n\n{detail[:3500]}",
        },
    )


def notify_telegram_drop(
    topic: dict,
    stats: dict,
    draft_dir: str,
    cover_path: str,
    csv_gh_url: str,
    devto_url: Optional[str] = None,
    devto_id: Optional[int] = None,
    devto_published: bool = False,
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
    if stats.get("slow_30m_plus_pct", 0) > 0:
        caption_lines.append(f"Key stat: {stats['slow_30m_plus_pct']}% took 30+ min to reply")
    elif stats.get("with_phone_pct", 0) >= 50:
        caption_lines.append(f"Key stat: {stats['with_phone_pct']}% direct phone coverage")
    elif stats.get("with_email_pct", 0) > 0:
        caption_lines.append(f"Key stat: {stats['with_email_pct']}% public emails found")

    if devto_url and devto_published:
        caption_lines.append(f"Dev.to LIVE: {devto_url}")
    elif devto_id:
        caption_lines.append(f"Dev.to DRAFT saved (ID {devto_id}) — tap Publish Dev.to Live below after review!")
    else:
        caption_lines.append("Drafts ready below (update DEVTO_API_KEY in GitHub Secrets for 1-tap Dev.to).")

    social = _extract_social_parts(draft_dir, topic)
    buttons: List[List[Dict[str, str]]] = []

    # Row 1: 1-tap Dev.to live publish (via Cloudflare Worker callback) OR open live + Medium Import
    row1: List[Dict[str, str]] = []
    if devto_id and not devto_published:
        row1.append({"text": "Publish Dev.to Live", "callback_data": f"pub_devto:{devto_id}"})
    elif devto_url:
        row1.append({"text": "Open Dev.to Live", "url": devto_url})
    row1.append({"text": "1-Click Medium Import", "url": "https://medium.com/p/import"})
    buttons.append(row1)

    # Row 2: Working mobile-safe share links (X intent + LinkedIn share-offsite URL)
    row2: List[Dict[str, str]] = []
    share_target = devto_url or csv_gh_url
    row2.append({"text": "Share Link on LinkedIn", "url": "https://www.linkedin.com/sharing/share-offsite/?url=" + urllib.parse.quote(share_target)})
    if social.get("x_intent"):
        row2.append({"text": "Post to X", "url": social["x_intent"]})
    buttons.append(row2)

    # Row 3: Open target Subreddit (clean link, no spammy query params) + Open Hashnode
    sub = (topic.get("subreddits") or ["r/webscraping"])[0].replace("r/", "").strip()
    buttons.append([
        {"text": f"Open r/{sub}", "url": f"https://www.reddit.com/r/{urllib.parse.quote(sub)}/"},
        {"text": "Open Hashnode", "url": "https://datafusionx.hashnode.dev"},
    ])

    # Row 4: Sample CSV + Regenerate callback
    actor_short = topic["actor_id"].split("/")[-1][:36]
    buttons.append([
        {"text": "25-Row Sample CSV", "url": csv_gh_url},
        {"text": "Regenerate Draft", "callback_data": f"regen:{actor_short}"},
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
        print("WARN: Telegram delivery failed. Check TELEGRAM_CHAT_ID and bot permissions.")
        return False

    # Tap-to-copy Dev.to URL (for Medium Import)
    if devto_url:
        _post_json(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "text": f"<b>Dev.to URL (tap to copy for Medium Import):</b>\n<code>{devto_url}</code>",
            },
        )

    # Reddit Part 1 & Part 2 (post natively in Reddit app — avoids mobile-web spam filter!)
    reddit_path = os.path.join(draft_dir, "reddit_post.md")
    if os.path.exists(reddit_path):
        with open(reddit_path, "r", encoding="utf-8") as f:
            raw_reddit = f.read()
        if "## Part 2:" in raw_reddit:
            p1, p2 = raw_reddit.split("## Part 2:", 1)
            _send_chunks(token, chat_id, p1.strip(), "REDDIT PART 1 (0 links, AutoMod-safe — paste inside Reddit app):")
            _send_chunks(token, chat_id, "## Part 2:" + p2.strip(), "REDDIT PART 2 (ONLY reply if someone asks in comments):")
        else:
            _send_chunks(token, chat_id, raw_reddit, "REDDIT DRAFT:")

    # Separate clean LinkedIn copy block (paste in LinkedIn app + attach cover PNG for 3x reach)
    if social.get("linkedin_text"):
        _send_chunks(token, chat_id, social["linkedin_text"], "LINKEDIN POST (copy & paste in LinkedIn app + attach cover image above):")

    # Separate clean X thread block
    if social.get("x_full"):
        _send_chunks(token, chat_id, social["x_full"], "X / TWITTER THREAD (tap Post to X button above for Post 1):")

    # Attach complete hashnode_ready.md as tap-to-open document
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
