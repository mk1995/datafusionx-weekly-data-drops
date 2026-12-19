#!/usr/bin/env python3
"""
Weekly "Live Data Drop" SEO / AEO Growth Automation Pipeline for Apify Actors.

1. Pulls real data from a rotating flagship Apify Actor (or reads a local
   storage/datasets/default folder for zero-cost testing).
2. Computes exact factual statistics and exports a free 25-row sample CSV.
3. Generates 3 humanized, channel-native drafts using your `humanize-writing`
   checklist (Gemini API, OpenAI API, or deterministic real-data writer):
     - article_devto_blog.md  (technical SEO + AEO guide with real numbers & code)
     - reddit_post.md         (plain-spoken builder breakdown + 25-row sample hook)
     - linkedin_x_post.md     (short punchy data drop + 4-post X thread)
4. Runs `humanize_linter.py` on every generated draft (auto-rewriting once via
   LLM if any AI tell or missing-number issue is flagged).
5. Optionally publishes `article_devto_blog.md` to Dev.to (draft or live) and/or
   Hashnode via official APIs.
"""

import argparse
import datetime as dt
import glob
import json
import os
import pprint
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from cover_gen import generate_cover_image
from style_check import HUMANIZE_SYSTEM_PROMPT, lint_text
from stats_engine import compute_dataset_stats, export_sample_csv
from telegram_notify import notify_telegram_drop, notify_telegram_error

AFFILIATE_PARAM = "fpr=lklf0"


def with_ref(url: str) -> str:
    if not url or "apify.com" not in url or "fpr=" in url:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{AFFILIATE_PARAM}"


def load_local_dataset(dataset_dir: str) -> List[dict]:
    files = sorted(
        p for p in glob.glob(os.path.join(dataset_dir, "*.json"))
        if not os.path.basename(p).startswith("__")
    )
    items: List[dict] = []
    for p in files:
        with open(p, "r", encoding="utf-8") as f:
            obj = json.load(f)
            if isinstance(obj, list):
                items.extend(obj)
            elif isinstance(obj, dict):
                items.append(obj)
    return items


def run_apify_actor(actor_id: str, run_input: dict, token: str) -> List[dict]:
    from apify_client import ApifyClient

    client = ApifyClient(token)
    print(f"Running Apify Actor {actor_id}...")
    run = client.actor(actor_id).call(run_input=run_input)
    if isinstance(run, dict):
        dataset_id = run["defaultDatasetId"]
    else:
        dataset_id = getattr(run, "default_dataset_id", None) or getattr(run, "defaultDatasetId", None)
    if not dataset_id:
        raise RuntimeError(f"Could not read default dataset ID from Apify run response: {type(run)}")
    raw_items = list(client.dataset(dataset_id).iterate_items())
    items = [it.model_dump() if hasattr(it, "model_dump") else dict(it) for it in raw_items]
    print(f"Fetched {len(items)} live items from dataset {dataset_id}.")
    return items


def call_llm(prompt: str) -> Optional[str]:
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()

    if gemini_key:
        override = os.environ.get("GEMINI_MODEL", "").strip()
        candidates = [override] if override else []
        for m in ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash", "gemini-2.5-flash"]:
            if m not in candidates:
                candidates.append(m)
        for model in candidates:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
            payload = {
                "system_instruction": {"parts": [{"text": HUMANIZE_SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                if txt:
                    print(f"LLM generated via {model}.")
                    return txt
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="replace")[:180]
                print(f"Gemini {model} HTTP {e.code}: {err_body}")
                continue
            except Exception as e:
                print(f"Gemini {model} error: {e}")
                continue

    if openai_key:
        model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        url = "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": model,
            "temperature": 0.55,
            "messages": [
                {"role": "system", "content": HUMANIZE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {openai_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print(f"OpenAI {model} error: {e}")

    return None


def generate_with_lint(prompt: str, fallback_text: str, min_words: int = 80) -> str:
    text = call_llm(prompt)
    if not text or len(text.split()) < min_words:
        if text:
            print(f"WARN: LLM output too short ({len(text.split())} words < {min_words}); using verified structured writer.")
        return fallback_text

    check = lint_text(text)
    if check["passed"]:
        return text

    # One automatic rewrite pass fixing exact flagged issues
    fix_prompt = (
        "Rewrite the draft below so it passes every humanize-writing check. "
        "Keep every real number, code block, and URL intact. Fix ONLY these flagged issues:\n"
        + "\n".join(f"- {iss}" for iss in check["issues"])
        + "\n\nDRAFT:\n"
        + text
    )
    rewritten = call_llm(fix_prompt)
    if rewritten and len(rewritten.split()) >= min_words:
        return rewritten
    return fallback_text


def build_deterministic_assets(topic: dict, stats: dict, sample_cols: List[str], today: str) -> Dict[str, str]:
    n = stats.get("total_records", 0)
    actor_name = topic["actor_name"]
    actor_id = topic["actor_id"]
    actor_canonical = topic["actor_url"].split("?")[0]
    actor_url = with_ref(actor_canonical)
    gh_repo = topic["github_repo"]
    niche = topic["niche_label"]
    target_q = topic["target_query"]
    tags_yaml = ", ".join(topic["devto_tags"][:4])

    # Build factual bullet points directly from real computed metrics (omit noisy 0.0% absent fields)
    metric_lines = [f"- Records analyzed: {n}"]
    if stats.get("with_phone", 0) > 0:
        metric_lines.append(f"- Direct phone numbers found: {stats['with_phone']} of {n} ({stats['with_phone_pct']}%)")
    if stats.get("with_email", 0) > 0:
        metric_lines.append(f"- Public business emails found: {stats['with_email']} of {n} ({stats['with_email_pct']}%)")
    if stats.get("with_website", 0) > 0:
        metric_lines.append(f"- Websites listed: {stats['with_website']} of {n} ({stats['with_website_pct']}%)")
    if "median_response_minutes" in stats:
        metric_lines.append(
            f"- Median quote response time: {stats['median_response_minutes']} minutes "
            f"({stats['slow_30m_plus_count']} of {stats['response_time_measured']} measured took 30+ minutes, or {stats['slow_30m_plus_pct']}%)"
        )
    if stats.get("missing_live_chat_count", 0) > 0:
        metric_lines.append(
            f"- Websites without a live-chat widget: {stats['missing_live_chat_count']} ({stats['missing_live_chat_pct']}%)"
        )
    if stats.get("missing_online_booking_count", 0) > 0:
        metric_lines.append(
            f"- Websites without online booking: {stats['missing_online_booking_count']} ({stats['missing_online_booking_pct']}%)"
        )
    if stats.get("paid_ads_count", 0) > 0:
        metric_lines.append(f"- Active paid ad placements: {stats['paid_ads_count']} ({stats['paid_ads_pct']}%)")
    if stats.get("google_verified_count", 0) > 0:
        metric_lines.append(f"- Google Verified / Guaranteed badge: {stats['google_verified_count']} ({stats['google_verified_pct']}%)")
    if stats.get("top_pros_count", 0) > 0:
        metric_lines.append(f"- Top Pro badge holders: {stats['top_pros_count']} ({stats['top_pros_pct']}%)")
    if "median_hires" in stats:
        metric_lines.append(
            f"- Median verified hires: {stats['median_hires']:,} (highest in sample: {stats['max_hires']:,})"
        )
    if stats.get("running_ads_count", 0) > 0:
        metric_lines.append(
            f"- Domains running active ad pixels: {stats['running_ads_count']} ({stats['running_ads_pct']}%)"
        )
    if stats.get("safe_to_send_count", 0) > 0:
        metric_lines.append(
            f"- Safe-to-send verified emails: {stats['safe_to_send_count']} ({stats['safe_to_send_pct']}%)"
        )
    if "median_price" in stats:
        metric_lines.append(
            f"- Median listing price: {stats['median_price']:,} (range {stats['min_price']:,} to {stats['max_price']:,})"
        )
    if "email_status_breakdown" in stats:
        bd = ", ".join(f"{k}: {v}" for k, v in stats["email_status_breakdown"].items())
        metric_lines.append(f"- Email verification breakdown: {bd}")
    if "median_rating" in stats:
        metric_lines.append(f"- Median rating: {stats['median_rating']} stars (median {stats.get('median_review_count', 0)} reviews)")
    if "top_ad_pixels" in stats:
        px_str = ", ".join(f"{k} ({v})" for k, v in stats["top_ad_pixels"])
        metric_lines.append(f"- Most common ad pixels: {px_str}")
    if "top_crm_tools" in stats:
        crm_str = ", ".join(f"{k} ({v})" for k, v in stats["top_crm_tools"])
        metric_lines.append(f"- Detected CRM and site tools: {crm_str}")
    if "top_cities" in stats:
        city_str = ", ".join(f"{k} ({v})" for k, v in stats["top_cities"][:4])
        metric_lines.append(f"- Top cities in sample: {city_str}")

    metrics_md = "\n".join(metric_lines)
    linkedin_bullets = "\n".join(metric_lines[1:6] if len(metric_lines) > 1 else metric_lines)
    x_bullets = "\n".join(metric_lines[1:5] if len(metric_lines) > 1 else metric_lines)
    run_input_pretty = pprint.pformat(topic["run_input"], indent=4, width=72, sort_dicts=False)
    cols_inline = ", ".join(f"`{c}`" for c in sample_cols[:10])

    # Pick strongest genuine non-zero highlight stat (NEVER put 0.0% in a headline!)
    if stats.get("slow_30m_plus_pct", 0) > 0:
        headline_stat = f"{stats['slow_30m_plus_pct']}% took 30+ minutes to reply"
    elif stats.get("missing_live_chat_pct", 0) > 0:
        headline_stat = f"{stats['missing_live_chat_pct']}% missing live chat"
    elif stats.get("safe_to_send_pct", 0) > 0:
        headline_stat = f"{stats['safe_to_send_pct']}% safe to send"
    elif stats.get("with_email_pct", 0) >= 20:
        headline_stat = f"{stats['with_email_pct']}% public email recovery"
    elif stats.get("with_phone_pct", 0) >= 50:
        headline_stat = f"{stats['with_phone_pct']}% direct phone coverage"
    elif "median_rating" in stats:
        headline_stat = f"{stats['median_rating']}-star median rating"
    else:
        headline_stat = f"{n} structured records"

    title_tmpl = topic.get("title_template") or "Field benchmark of {n} {niche}: {headline_stat}"
    article_title = title_tmpl.format(n=n, niche=niche, headline_stat=headline_stat)
    opening_para = topic.get("opening_paragraph") or (
        f"Most scraped spreadsheets stop at basic names without showing which listings are actually active. "
        f"On {today}, we pulled {n} {niche} to check field coverage and real buying signals."
    )
    caveat_para = topic.get("caveat") or (
        "Not every listing publishes every contact field on its public card. Pairing directory exports with "
        "website enrichment or direct phone follow-up closes most of the gap."
    )
    faq_q1 = topic.get("faq_q1") or "What buying signals matter most in this dataset?"
    faq_a1 = topic.get("faq_a1") or (
        "Verified badges, response speed, active ad signals, and clean contact coverage separate real prospects from dormant listings."
    )

    article = f"""---
title: "{article_title}"
published: false
description: "Field breakdown of {n} {niche} ({today}): {headline_stat}, exact JSON schema, Python extraction code, and a 25-row sample CSV."
tags: {tags_yaml}
canonical_url: {actor_canonical}
---

{opening_para}

On {today}, we pulled **{n} {niche}** using [{actor_name}]({actor_url}) to check what the raw JSON looks like in practice.

## What the {n}-record sample showed

{metrics_md}

One practical caveat from this run: {caveat_para}

## How to reproduce this pull in Python

Install `apify-client`, set `APIFY_TOKEN`, and run this input against `{actor_id}`.

```python
from apify_client import ApifyClient

client = ApifyClient("YOUR_APIFY_TOKEN")
run = client.actor("{actor_id}").call(
    run_input={run_input_pretty}
)

dataset_id = run["defaultDatasetId"] if isinstance(run, dict) else run.default_dataset_id
items = list(client.dataset(dataset_id).iterate_items())
print(f"Pulled {{len(items)}} records")
```

The dataset exports directly to JSON, CSV, or Excel with flat columns including {cols_inline}.

## Quick answers ({target_q})

### {faq_q1}
{faq_a1}

### Can this run inside n8n, Clay, or AI agents via MCP?
Yes. Call `https://api.apify.com/v2/acts/{actor_id.replace('/', '~')}/run-sync-get-dataset-items` from n8n or Clay, or attach `{actor_id}` directly to Claude or Cursor through the Apify MCP Server:

```json
{{
  "mcpServers": {{
    "apify": {{
      "url": "https://mcp.apify.com/?tools={actor_id}"
    }}
  }}
}}
```

### Where can I get the sample CSV and Python CLI?
You can inspect the 25-row sample CSV at [sample_25_rows.csv on GitHub](https://github.com/mk1995/datafusionx-weekly-data-drops/blob/main/drops/{today}-{topic['slug']}/sample_25_rows.csv), grab the open-source Python CLI at [{gh_repo}]({gh_repo}), or run the hosted Actor directly on Apify at [{actor_url}]({actor_url}).
"""

    csv_gh_url = f"https://github.com/mk1995/datafusionx-weekly-data-drops/blob/main/drops/{today}-{topic['slug']}/sample_25_rows.csv"
    actor_slug_only = actor_id.split("/")[-1]
    contact_url = f"https://mk1995.github.io/contact/?source=hashnode&actor={actor_slug_only}"
    seo_title = f"{actor_name}: {n} Real Records Benchmark"[:60]
    seo_desc = f"Real {n}-record breakdown ({headline_stat}), exact JSON columns, Python code, Apify MCP setup, and free 25-row sample CSV."[:156]
    hn_tags = ", ".join(topic["devto_tags"][:4] + (["data-engineering"] if "data-engineering" not in topic["devto_tags"] else []))
    hn_slug = f"{topic['slug']}-benchmark-{today}"
    hn_subtitle = f"{headline_stat} — exact JSON columns, runnable Python code, and a free 25-row CSV from {n} live records."

    hashnode_md = f"""# Hashnode Ready-to-Paste Package

> Copy each metadata box into Hashnode's right-hand Publish Settings panel, then paste everything below `--- PASTE BODY BELOW INTO HASHNODE EDITOR ---` directly into the article body.

## 1. Hashnode Publish Settings (copy-paste fields)

- **Title:** {article_title}
- **Subtitle:** {hn_subtitle}
- **Slug:** `{hn_slug}`
- **Tags (pick up to 5):** `{hn_tags}`
- **Canonical URL (Are you republishing?):** `{actor_canonical}`
- **SEO Title (max 60 chars):** {seo_title}
- **SEO Description (max 156 chars):** {seo_desc}
- **Cover / OG Image (upload file):** `cover_1200x630.png` (sent in Telegram right above this file; HTTPS fallback: `https://manojkarki2020.com.np/og-image.jpg`)

--- PASTE BODY BELOW INTO HASHNODE EDITOR ---

{opening_para}

On {today}, we ran **{n} {niche}** through [{actor_name}]({actor_url}) and recorded the exact field coverage below.

## Dataset findings ({n} records)

{metrics_md}

One practical caveat from this run: {caveat_para}

## Reproducing the pull in Python

Install `apify-client`, export `APIFY_TOKEN`, and run this input against `{actor_id}`:

```python
from apify_client import ApifyClient

client = ApifyClient("YOUR_APIFY_TOKEN")
run = client.actor("{actor_id}").call(
    run_input={run_input_pretty}
)

dataset_id = run["defaultDatasetId"] if isinstance(run, dict) else run.default_dataset_id
items = list(client.dataset(dataset_id).iterate_items())
print(f"Pulled {{len(items)}} records")
```

Every run exports cleanly to JSON, CSV, or Excel with flat fields including {cols_inline}.

## Connecting to n8n, Clay, or AI agents via MCP

Call the hosted endpoint directly from n8n or Clay (`https://api.apify.com/v2/acts/{actor_id.replace('/', '~')}/run-sync-get-dataset-items`), or attach `{actor_id}` to Claude Desktop or Cursor through Apify's MCP server:

```json
{{
  "mcpServers": {{
    "apify": {{
      "url": "https://mcp.apify.com/?tools={actor_id}"
    }}
  }}
}}
```

## FAQ: {target_q}

### {faq_q1}
{faq_a1}

### Where can I download the 25-row sample CSV and Python CLI?
- **25-row sample CSV:** [sample_25_rows.csv on GitHub]({csv_gh_url})
- **Open-source Python CLI:** [{gh_repo}]({gh_repo})
- **Hosted Apify Actor:** [{actor_name}]({actor_url})
- **Custom scraper or workflow request:** [Send specs directly]({contact_url})
"""

    reddit_lines = "\n".join(metric_lines[1:7] if len(metric_lines) > 1 else metric_lines)
    reddit = f"""# Reddit draft (Suggested subreddits: {', '.join(topic['subreddits'])})

## Part 1: Main post (0 links, 0 engagement-bait - AutoMod safe)

**Title:** Sanity check on {n} {niche} ({headline_stat}) — seeing the same pattern?

Was auditing {n} {niche} earlier this week to see how contact coverage and response speeds actually look in practice.

Here is what stood out from the numbers:
{reddit_lines}

One catch worth noting: {caveat_para}

Curious if others working in this vertical are seeing similar numbers on reply delays and missing site chat, or if it varies a lot by city.

---

## Part 2: Natural reply (ONLY use if someone asks in comments how you pulled the data)

Put a small 25-row sample CSV on GitHub if you want to check the raw columns: {csv_gh_url}

I used a small Python script ({gh_repo}) backed by an Apify actor ({actor_url}) so I did not have to manage proxies locally.
"""

    linkedin_x = f"""# LinkedIn post

We pulled {n} {niche} on {today} to test what real buying signals look like on the ground.

Key findings:
{linkedin_bullets}

Generic directories stop at a business name and street address. Knowing who already pays for ads, how fast they reply, and what is missing on their site changes the first outreach line.

Open-source Python CLI: {gh_repo}
Hosted Apify Actor: {actor_url}

---

# X / Twitter 3-post thread

**Post 1/3:**
Pulled {n} {niche} on {today} ({headline_stat}).

Quick snapshot:
{x_bullets}

**Post 2/3:**
Scraping business names is easy; filtering by active ad spend, response time, verified hires, and missing site widgets is what keeps reply rates up.

**Post 3/3:**
Open-source Python CLI to reproduce this pull on any city or niche: {gh_repo}
Hosted Actor on Apify (JSON/CSV/MCP ready): {actor_url}
"""

    return {
        "article_devto_blog.md": article.strip() + "\n",
        "hashnode_ready.md": hashnode_md.strip() + "\n",
        "reddit_post.md": reddit.strip() + "\n",
        "linkedin_x_post.md": linkedin_x.strip() + "\n",
    }


def publish_devto(article_md: str) -> Dict[str, Any]:
    api_key = os.environ.get("DEVTO_API_KEY", "").strip()
    if not api_key:
        return {}
    live = os.environ.get("DEVTO_PUBLISH", "false").lower() == "true"
    body_md = article_md.replace("published: false", f"published: {'true' if live else 'false'}", 1)
    payload = {"article": {"body_markdown": body_md}}
    req = urllib.request.Request(
        "https://dev.to/api/articles",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "api-key": api_key,
            "Accept": "application/vnd.forem.api-v1+json",
            "Content-Type": "application/json",
            "User-Agent": "datafusionx-growth-pipeline",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        art_id = data.get("id")
        url = data.get("url")
        print(f"Published to Dev.to (id={art_id}, published={live}): {url}")
        return {"id": art_id, "url": url, "published": live}
    except urllib.error.HTTPError as e:
        print(f"WARN: Dev.to API HTTP {e.code} (update DEVTO_API_KEY in GitHub Secrets if rotated): {e.read().decode('utf-8', errors='replace')[:180]}")
        return {}
    except Exception as e:
        print(f"WARN: Dev.to publish error: {e}")
        return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Weekly Live Data Drop SEO/AEO Automation Pipeline")
    parser.add_argument("--topics", default=os.path.join(os.path.dirname(__file__), "topics.json"))
    parser.add_argument("--topic-index", type=int, default=None, help="Specific topic index from topics.json (default: smart auto-rotation)")
    parser.add_argument("--actor-id", default=None, help="Override with ANY Apify Actor ID (e.g. devil_port369-owner/walmart-scraper)")
    parser.add_argument("--run-input-json", default=None, help="Custom JSON string for Actor run_input (overrides topic default)")
    parser.add_argument("--niche-label", default=None, help="Optional custom niche/scenario label for the article")
    parser.add_argument("--local-dataset", default=None, help="Use a local Apify dataset folder instead of running a cloud Actor")
    parser.add_argument("--out-root", default=os.path.join(os.path.dirname(__file__), "drops"))
    parser.add_argument("--drafts-root", default=os.path.join(os.path.dirname(__file__), "drafts"))
    parser.add_argument("--min-records", type=int, default=5, help="Abort publishing if dataset has fewer than N records")
    parser.add_argument("--publish-devto", action="store_true", help="Send article to Dev.to if DEVTO_API_KEY is set")
    args = parser.parse_args()

    with open(args.topics, "r", encoding="utf-8") as f:
        topics = json.load(f)

    today_date = dt.date.today()
    today = today_date.isoformat()
    slot = max(0, (today_date - dt.date(2026, 1, 1)).days // 3)
    if args.topic_index is not None:
        idx = args.topic_index % len(topics)
        variant_cycle = 0
    else:
        idx = slot % len(topics)
        variant_cycle = slot // len(topics)

    topic = dict(topics[idx])
    topic["run_input"] = dict(topic["run_input"])
    variants = topic.get("variants") or []
    if variants and args.topic_index is None and not args.actor_id:
        v = variants[variant_cycle % len(variants)]
        topic["slug"] = v.get("slug", topic["slug"])
        topic["niche_label"] = v.get("niche_label", topic["niche_label"])
        if v.get("run_input_override"):
            topic["run_input"].update(v["run_input_override"])

    # Optional on-demand Actor & custom JSON input override (works for ANY of your 50+ Apify Actors!)
    if args.actor_id:
        aid = args.actor_id.strip()
        if "/" not in aid:
            aid = f"devil_port369-owner/{aid}"
        matched = next((t for t in topics if t["actor_id"].lower() == aid.lower()), None)
        if matched:
            topic = dict(matched)
            topic["run_input"] = dict(matched["run_input"])
        else:
            slug_part = aid.split("/")[-1]
            pretty_name = slug_part.replace("-", " ").title()
            topic = {
                "slug": slug_part,
                "actor_id": aid,
                "actor_name": pretty_name,
                "actor_url": f"https://apify.com/{aid}",
                "github_repo": "https://github.com/mk1995",
                "target_query": f"how to scrape data with {pretty_name}",
                "subreddits": ["r/webscraping", "r/leadgeneration", "r/n8n"],
                "devto_tags": ["webscraping", "python", "automation", "apify"],
                "niche_label": f"live records extracted with {pretty_name}",
                "persona": "developers, analysts, and automation engineers",
                "story_angle": f"Real-world extraction benchmark and field-coverage audit using {pretty_name}",
                "run_input": {},
            }

    if args.run_input_json and args.run_input_json.strip():
        custom_inp = json.loads(args.run_input_json)
        if not isinstance(custom_inp, dict):
            raise ValueError("--run-input-json must be a JSON object")
        topic["run_input"] = custom_inp

    if args.niche_label and args.niche_label.strip():
        topic["niche_label"] = args.niche_label.strip()
        safe_slug = "".join(ch if ch.isalnum() else "-" for ch in args.niche_label.lower()).strip("-")
        while "--" in safe_slug:
            safe_slug = safe_slug.replace("--", "-")
        topic["slug"] = safe_slug[:48] or topic["slug"]

    print(f"Selected topic [{idx}] (slot {slot}): {topic['slug']} ({topic['actor_id']})")

    if args.local_dataset:
        items = load_local_dataset(args.local_dataset)
        print(f"Loaded {len(items)} items from local dataset {args.local_dataset}.")
    else:
        token = os.environ.get("APIFY_TOKEN", "").strip()
        if not token:
            print("Error: Set APIFY_TOKEN (or pass --local-dataset for offline test).", file=sys.stderr)
            return 1
        items = run_apify_actor(topic["actor_id"], topic["run_input"], token)

    if len(items) < args.min_records:
        msg = (
            f"Run aborted for {topic['actor_id']}: only {len(items)} items returned (minimum {args.min_records}).\n"
            f"Input used: {json.dumps(topic['run_input'])}\n"
            f"Tip: try a broader query or an account/city with more public records (for Instagram Following, use a public handle that follows 50+ accounts like garyvee or hubspot)."
        )
        print(f"Error: {msg}", file=sys.stderr)
        notify_telegram_error(topic["actor_name"], msg)
        return 1

    drop_dir = os.path.join(args.out_root, f"{today}-{topic['slug']}")
    draft_dir = os.path.join(args.drafts_root, f"{today}-{topic['slug']}")
    os.makedirs(drop_dir, exist_ok=True)
    os.makedirs(draft_dir, exist_ok=True)

    stats = compute_dataset_stats(items, topic["actor_id"])
    with open(os.path.join(drop_dir, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2)

    csv_path = os.path.join(drop_dir, "sample_25_rows.csv")
    sample_cols = export_sample_csv(items, csv_path, max_rows=25)
    print(f"Exported 25-row sample CSV ({len(sample_cols)} columns) -> {csv_path}")

    fallback = build_deterministic_assets(topic, stats, sample_cols, today)
    cover_title = fallback["article_devto_blog.md"].splitlines()[1].replace('title: "', '').rstrip('"')
    cover_sub = f"{topic['actor_name']} · {today} · Free 25-row CSV on GitHub"
    cover_path = generate_cover_image(draft_dir, cover_title, cover_sub, topic["actor_id"], stats)
    print(f"Generated OG/cover image -> {cover_path}")

    stats_json = json.dumps(stats, indent=2)
    csv_gh_url = f"https://github.com/mk1995/datafusionx-weekly-data-drops/blob/main/drops/{today}-{topic['slug']}/sample_25_rows.csv"

    hn_header = fallback["hashnode_ready.md"].split("--- PASTE BODY BELOW INTO HASHNODE EDITOR ---", 1)[0]
    actor_ref_url = with_ref(topic["actor_url"])
    prompts = {
        "article_devto_blog.md": (
            f"Write an original, human-sounding technical field-notes article (300-480 words) in Markdown for {topic.get('persona', 'developers and growth teams')}.\n"
            f"Keep the exact YAML frontmatter from the template below, EXCEPT you may sharpen the `title` so it reads naturally and never uses a generic formula.\n"
            f"Story angle: {topic.get('story_angle', topic['target_query'])}\n"
            f"Target search query: {topic['target_query']}\n"
            f"Actor CTA URL (ALWAYS use this exact referral link in body): {actor_ref_url} | GitHub CLI: {topic['github_repo']}\n"
            f"Verified real stats (ONLY use these numbers, NEVER invent numbers, NEVER headline a 0% missing field as a failure):\n{stats_json}\n\n"
            f"Structure freely with clear H2s, concrete numbers, 1 honest caveat explaining why any missing field behaves that way on the target site, "
            f"a runnable Python snippet calling `{topic['actor_id']}`, an Apify MCP JSON snippet, and 2 scenario-specific FAQ H3 answers.\n\n"
            f"Base frontmatter:\n" + fallback["article_devto_blog.md"].split("\n\n", 1)[0]
        ),
        "hashnode_ready.md": (
            f"Keep the EXACT Hashnode Publish Settings header block below verbatim, followed by `--- PASTE BODY BELOW INTO HASHNODE EDITOR ---`, "
            f"then write a fresh, distinct human technical guide (320-500 words) for {topic.get('persona', 'engineers')} using a DIFFERENT opening and structure from Dev.to.\n"
            f"Story angle: {topic.get('story_angle', topic['target_query'])}\n"
            f"Include H2 findings, 1 honest caveat, runnable Python code calling `{topic['actor_id']}`, Apify MCP JSON, 2 FAQ H3s, and links to "
            f"{actor_ref_url} and {topic['github_repo']}.\n"
            f"Verified real stats ONLY:\n{stats_json}\n\n"
            f"EXACT HEADER BLOCK TO KEEP:\n{hn_header}--- PASTE BODY BELOW INTO HASHNODE EDITOR ---"
        ),
        "reddit_post.md": (
            f"Write a 2-part natural Reddit discussion post (150-280 words total) for {', '.join(topic['subreddits'])} sharing real findings from checking "
            f"{stats['total_records']} {topic['niche_label']}.\n"
            f"- Part 1 (Main Post): ZERO URLs, ZERO links, ZERO emojis, and STRICTLY FORBIDDEN AutoMod trigger phrases "
            f"(NEVER write 'drop a comment', 'comment below', 'DM me', 'want the CSV', 'want the script', 'I scraped', 'tool', 'Apify', or 'Actor'). "
            f"Share 5-6 concrete observations from the real stats and end with a genuine discussion question for peers in the subreddit.\n"
            f"- Part 2 (Reply ONLY if asked in comments): Short 2-line casual reply sharing the sample CSV ({csv_gh_url}), Python CLI ({topic['github_repo']}), and Apify Actor referral link ({actor_ref_url}).\n"
            f"Real stats ONLY:\n{stats_json}"
        ),
        "linkedin_x_post.md": (
            f"Write 1 short LinkedIn post (100-150 words) + 1 three-post X thread sharing concrete numbers from pulling "
            f"{stats['total_records']} {topic['niche_label']} on {today}. Zero emojis, zero buzzwords. Link {topic['github_repo']} and {actor_ref_url}.\n"
            f"Real stats ONLY:\n{stats_json}"
        ),
    }

    min_word_map = {
        "article_devto_blog.md": 180,
        "hashnode_ready.md": 220,
        "reddit_post.md": 90,
        "linkedin_x_post.md": 90,
    }
    all_passed = True
    for fname, prompt in prompts.items():
        content = generate_with_lint(prompt, fallback[fname], min_words=min_word_map.get(fname, 80))
        out_path = os.path.join(draft_dir, fname)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(content)
        lint = lint_text(content)
        status = "PASS" if lint["passed"] else "WARN"
        print(f"[{status}] {fname}: words={lint['word_count']}, numbers={lint['number_count']}, issues={lint['issues']}")
        if not lint["passed"]:
            all_passed = False

    devto_info: Dict[str, Any] = {}
    if args.publish_devto and all_passed:
        with open(os.path.join(draft_dir, "article_devto_blog.md"), "r", encoding="utf-8") as f:
            devto_info = publish_devto(f.read())
    elif args.publish_devto and not all_passed:
        print("Skipping Dev.to auto-publish because humanize linter flagged issues.")

    csv_gh_url = f"https://github.com/mk1995/datafusionx-weekly-data-drops/blob/main/drops/{today}-{topic['slug']}/sample_25_rows.csv"
    notify_telegram_drop(
        topic,
        stats,
        draft_dir,
        cover_path,
        csv_gh_url,
        devto_url=devto_info.get("url"),
        devto_id=devto_info.get("id"),
        devto_published=bool(devto_info.get("published")),
    )

    print(f"\nPublic sample -> {drop_dir}")
    print(f"Private drafts -> {draft_dir} (linter_all_passed={all_passed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
