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
from telegram_notify import notify_telegram_drop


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
        model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
        payload = {
            "system_instruction": {"parts": [{"text": HUMANIZE_SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.55},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()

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
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"].strip()

    return None


def generate_with_lint(prompt: str, fallback_text: str) -> str:
    text = call_llm(prompt)
    if not text:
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
    return rewritten or text


def build_deterministic_assets(topic: dict, stats: dict, sample_cols: List[str], today: str) -> Dict[str, str]:
    n = stats.get("total_records", 0)
    actor_name = topic["actor_name"]
    actor_id = topic["actor_id"]
    actor_url = topic["actor_url"]
    gh_repo = topic["github_repo"]
    niche = topic["niche_label"]
    target_q = topic["target_query"]
    tags_yaml = ", ".join(topic["devto_tags"][:4])

    # Build factual bullet points directly from real computed metrics
    metric_lines = [f"- Records analyzed: {n}"]
    if "with_phone" in stats:
        metric_lines.append(f"- Phone numbers found: {stats['with_phone']} of {n} ({stats['with_phone_pct']}%)")
    if "with_email" in stats:
        metric_lines.append(f"- Public business emails found: {stats['with_email']} of {n} ({stats['with_email_pct']}%)")
    if "with_website" in stats:
        metric_lines.append(f"- Websites listed: {stats['with_website']} of {n} ({stats['with_website_pct']}%)")
    if "median_response_minutes" in stats:
        metric_lines.append(
            f"- Median quote response time: {stats['median_response_minutes']} minutes "
            f"({stats['slow_30m_plus_count']} of {stats['response_time_measured']} measured took 30+ minutes, or {stats['slow_30m_plus_pct']}%)"
        )
    if "missing_live_chat_count" in stats:
        metric_lines.append(
            f"- Websites without a live-chat widget: {stats['missing_live_chat_count']} ({stats['missing_live_chat_pct']}%)"
        )
    if "missing_online_booking_count" in stats:
        metric_lines.append(
            f"- Websites without online booking: {stats['missing_online_booking_count']} ({stats['missing_online_booking_pct']}%)"
        )
    if "paid_ads_count" in stats:
        metric_lines.append(f"- Active paid ad placements: {stats['paid_ads_count']} ({stats['paid_ads_pct']}%)")
    if "google_verified_count" in stats:
        metric_lines.append(f"- Google Verified / Guaranteed badge: {stats['google_verified_count']} ({stats['google_verified_pct']}%)")
    if "top_pros_count" in stats:
        metric_lines.append(f"- Top Pro badge holders: {stats['top_pros_count']} ({stats['top_pros_pct']}%)")
    if "median_hires" in stats:
        metric_lines.append(
            f"- Median verified hires: {stats['median_hires']:,} (highest in sample: {stats['max_hires']:,})"
        )
    if "running_ads_count" in stats:
        metric_lines.append(
            f"- Domains running active ad pixels: {stats['running_ads_count']} ({stats['running_ads_pct']}%)"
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

    metrics_md = "\n".join(metric_lines)
    linkedin_bullets = "\n".join(metric_lines[1:6] if len(metric_lines) > 1 else metric_lines)
    x_bullets = "\n".join(metric_lines[1:5] if len(metric_lines) > 1 else metric_lines)
    run_input_pretty = pprint.pformat(topic["run_input"], indent=4, width=72, sort_dicts=False)
    cols_inline = ", ".join(f"`{c}`" for c in sample_cols[:10])

    headline_stat = (
        f"{stats['slow_30m_plus_pct']}% took 30+ minutes to reply"
        if "slow_30m_plus_pct" in stats
        else (
            f"{stats['with_email_pct']}% exposed a public email"
            if "with_email_pct" in stats
            else f"{n} records parsed cleanly"
        )
    )

    article = f"""---
title: "We pulled {n} {niche}: {headline_stat}"
published: false
description: "Real dataset breakdown of {n} {niche} ({today}), exact JSON fields, Python extraction code, and a 25-row sample CSV."
tags: {tags_yaml}
canonical_url: {actor_url}
---

Most local lead lists stop at business name and phone number. That makes cold outreach hard because you cannot tell who actually spends money on ads or who is dropping inbound leads.

On {today}, we ran a fresh extraction of **{n} {niche}** using [{actor_name}]({actor_url}) to see what the raw numbers look like in practice.

## What the {n}-record dataset showed

{metrics_md}

One honest caveat from this pull: not every listing publishes a website or an email on its main page. When an email is missing on the profile card, website contact enrichment recovers part of the gap, while phone-only listings still work for SMS or call-based follow-up.

## How to reproduce this pull in Python

Install `apify-client`, set `APIFY_TOKEN`, and run the exact input below against `{actor_id}`.

```python
from apify_client import ApifyClient

client = ApifyClient("YOUR_APIFY_TOKEN")
run = client.actor("{actor_id}").call(
    run_input={run_input_pretty}
)

items = list(client.dataset(run["defaultDatasetId"]).iterate_items())
print(f"Pulled {{len(items)}} records")
```

The dataset exports directly to JSON, CSV, or Excel with flat columns including {cols_inline}.

## Quick answers ({target_q})

### What buying signals matter most in this dataset?
Active ad spend, verified badges, response time in minutes, and missing site widgets (live chat or booking) separate businesses with budget and urgency from dormant directory listings.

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

### Where can I get the CLI script and sample CSV?
The companion Python CLI is open source at [{gh_repo}]({gh_repo}), and you can run the hosted Actor directly on Apify at [{actor_url}]({actor_url}). If you plan to cold email the extracted addresses, run them through [Bulk Email Verifier](https://apify.com/devil_port369-owner/email-verifier) ($0.95/1K on Gold) first so bounces stay low.
"""

    csv_gh_url = f"https://github.com/mk1995/datafusionx-weekly-data-drops/blob/main/drops/{today}-{topic['slug']}/sample_25_rows.csv"
    actor_slug_only = actor_id.split("/")[-1]
    contact_url = f"https://mk1995.github.io/contact/?source=hashnode&actor={actor_slug_only}"
    seo_title = f"{actor_name}: {n} {niche} Dataset Benchmark"
    if len(seo_title) > 60:
        seo_title = f"{actor_name} Benchmark ({n} Real Records)"[:60]
    seo_desc = f"Real {n}-record dataset benchmark ({headline_stat}), exact JSON columns, Python extraction code, Apify MCP setup, and free 25-row sample CSV."[:156]
    hn_tags = ", ".join(topic["devto_tags"][:4] + (["data-engineering"] if "data-engineering" not in topic["devto_tags"] else []))
    hn_slug = f"{topic['slug']}-dataset-benchmark-{today}"
    hn_subtitle = f"Exact field coverage, response-time splits, runnable Python code, and a free 25-row CSV from {n} live records."

    hashnode_md = f"""# Hashnode Ready-to-Paste Package

> Copy each metadata box into Hashnode's right-hand Publish Settings panel, then paste everything below `--- PASTE BODY BELOW INTO HASHNODE EDITOR ---` directly into the article body.

## 1. Hashnode Publish Settings (copy-paste fields)

- **Title:** We pulled {n} {niche}: {headline_stat}
- **Subtitle:** {hn_subtitle}
- **Slug:** `{hn_slug}`
- **Tags (pick up to 5):** `{hn_tags}`
- **Canonical URL (Are you republishing?):** `{actor_url}`
- **SEO Title (max 60 chars):** {seo_title}
- **SEO Description (max 156 chars):** {seo_desc}
- **Cover / OG Image (upload file):** `cover_1200x630.png` (or `cover_1200x630.svg` in this same folder; instant HTTPS fallback: `https://manojkarki2020.com.np/og-image.jpg`)

--- PASTE BODY BELOW INTO HASHNODE EDITOR ---

Cold outreach lists usually stop at a business name and phone number. Without extra signals, you cannot separate companies actively paying for leads from dormant directory listings.

On {today}, we ran a fresh extraction of **{n} {niche}** with [{actor_name}]({actor_url}) and checked what actually came back in the raw JSON.

## Dataset findings ({n} records)

{metrics_md}

One practical caveat from this run: not every listing exposes a direct website or public email on the directory card. Enabling website contact enrichment recovers a solid share from subpages, while phone-only listings still work well for SMS or call-first workflows.

## Reproducing the pull in Python

Install `apify-client`, export `APIFY_TOKEN`, and run this exact input against `{actor_id}`:

```python
from apify_client import ApifyClient

client = ApifyClient("YOUR_APIFY_TOKEN")
run = client.actor("{actor_id}").call(
    run_input={run_input_pretty}
)

items = list(client.dataset(run["defaultDatasetId"]).iterate_items())
print(f"Pulled {{len(items)}} records")
```

Every run exports cleanly to JSON, CSV, or Excel with flat fields including {cols_inline}.

## Connecting to n8n, Clay, or AI agents via MCP

You can call the hosted endpoint directly from n8n or Clay (`https://api.apify.com/v2/acts/{actor_id.replace('/', '~')}/run-sync-get-dataset-items`), or attach `{actor_id}` to Claude Desktop or Cursor through Apify's MCP server:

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

### Which signals separate high-intent prospects in this dataset?
Active ad placements, verified badges, slow quote response times (30+ minutes), and missing site widgets (live chat or online booking) point straight to businesses with active spend and immediate conversion leaks.

### Where can I download the 25-row sample CSV and Python CLI?
- **25-row sample CSV:** [sample_25_rows.csv on GitHub]({csv_gh_url})
- **Open-source Python CLI:** [{gh_repo}]({gh_repo})
- **Hosted Apify Actor:** [{actor_name}]({actor_url})
- **Email list hygiene:** Verify extracted addresses first with [Bulk Email Verifier](https://apify.com/devil_port369-owner/email-verifier) ($0.95/1K on Gold) to keep bounce rates low.
- **Custom scraper or workflow request:** [Send specs directly]({contact_url})
"""

    reddit = f"""# Reddit draft (Suggested subreddits: {', '.join(topic['subreddits'])})

## Part 1: Main post (0 links - AutoMod safe)

**Title:** I pulled {n} {niche} to check response times and contact coverage. Here are the raw numbers.

Ran a fresh pull of {n} {niche} on {today} to test which outreach angles hold up in real data instead of guessing.

Here is what actually came back from the {n} records:
{metrics_md}

A few practical notes if you build lists in this niche:
1. Do not assume every advertiser has an email on their listing. Checking website subpages recovers a big chunk that directory-only scrapes miss.
2. Phone-only pros with high review counts and slow reply times are usually better fits for call or SMS follow-up than cold email.
3. Always run scraped emails through SMTP and catch-all verification before loading a sequencer.

I exported a clean 25-row sample CSV with columns ({cols_inline}). Drop a comment if you want the CSV link or the open-source Python script I used to pull it.

---

## Part 2: First comment (or reply when people ask for the CSV / script)

Here is the 25-row sample CSV so you can inspect the exact columns before building anything:
- Sample CSV: {csv_gh_url}
- Open-source Python CLI: {gh_repo}
- Hosted Apify Actor (if you do not want to manage proxies locally): {actor_url}

Let me know what city or trade you want tested next and I can pull a small sample.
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


def publish_devto(article_md: str) -> Optional[str]:
    api_key = os.environ.get("DEVTO_API_KEY", "").strip()
    if not api_key:
        return None
    live = os.environ.get("DEVTO_PUBLISH", "false").lower() == "true"
    body_md = article_md.replace("published: false", f"published: {'true' if live else 'false'}", 1)
    payload = {"article": {"body_markdown": body_md}}
    req = urllib.request.Request(
        "https://dev.to/api/articles",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "User-Agent": "datafusionx-growth-pipeline",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    url = data.get("url")
    print(f"Published to Dev.to (published={live}): {url}")
    return url


def main() -> int:
    parser = argparse.ArgumentParser(description="Weekly Live Data Drop SEO/AEO Automation Pipeline")
    parser.add_argument("--topics", default=os.path.join(os.path.dirname(__file__), "topics.json"))
    parser.add_argument("--topic-index", type=int, default=None, help="Specific topic index (default: rotates by ISO week)")
    parser.add_argument("--local-dataset", default=None, help="Use a local Apify dataset folder instead of running a cloud Actor")
    parser.add_argument("--out-root", default=os.path.join(os.path.dirname(__file__), "drops"))
    parser.add_argument("--drafts-root", default=os.path.join(os.path.dirname(__file__), "drafts"))
    parser.add_argument("--publish-devto", action="store_true", help="Publish article to Dev.to if DEVTO_API_KEY is set")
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
    if variants and args.topic_index is None:
        v = variants[variant_cycle % len(variants)]
        topic["slug"] = v.get("slug", topic["slug"])
        topic["niche_label"] = v.get("niche_label", topic["niche_label"])
        if v.get("run_input_override"):
            topic["run_input"].update(v["run_input_override"])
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

    if not items:
        print("Error: 0 items returned; aborting drop generation.", file=sys.stderr)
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

    hn_header = fallback["hashnode_ready.md"].split("--- PASTE BODY BELOW INTO HASHNODE EDITOR ---", 1)[0]
    prompts = {
        "article_devto_blog.md": (
            f"Write a technical SEO + AEO field-notes article in Markdown (keep the exact YAML frontmatter from the template below) "
            f"about analyzing {stats['total_records']} {topic['niche_label']} on {today}.\n"
            f"Target search query: {topic['target_query']}\n"
            f"Actor URL: {topic['actor_url']}\n"
            f"GitHub CLI: {topic['github_repo']}\n"
            f"Verified real stats (ONLY use these numbers, do not invent any):\n{stats_json}\n\n"
            f"Include: a clear H2 with the real numbers, 1 honest caveat from the data, a runnable Python snippet calling `{topic['actor_id']}`, "
            f"an Apify MCP JSON snippet, and 2 short FAQ H3 answers.\n\n"
            f"Use this exact frontmatter at top:\n" + fallback["article_devto_blog.md"].split("\n\n", 1)[0]
        ),
        "hashnode_ready.md": (
            f"Keep the EXACT Hashnode Publish Settings header block below verbatim, followed by `--- PASTE BODY BELOW INTO HASHNODE EDITOR ---`, "
            f"then write a fresh, natural human technical guide analyzing {stats['total_records']} {topic['niche_label']} on {today} "
            f"(different phrasing from Dev.to, same verified numbers only).\n"
            f"Include H2 findings, 1 honest caveat, runnable Python code calling `{topic['actor_id']}`, Apify MCP JSON, 2 FAQ H3s, and links to "
            f"{topic['actor_url']} and {topic['github_repo']}.\n"
            f"Verified real stats ONLY:\n{stats_json}\n\n"
            f"EXACT HEADER BLOCK TO KEEP:\n{hn_header}--- PASTE BODY BELOW INTO HASHNODE EDITOR ---"
        ),
        "reddit_post.md": (
            f"Write a 2-part plain-spoken Reddit draft for {', '.join(topic['subreddits'])} sharing real findings from pulling "
            f"{stats['total_records']} {topic['niche_label']} on {today}.\n"
            f"- Part 1 (Main Post): ZERO URLs or links (so AutoMod never flags it), zero sales pitch, zero emojis, real numbers only, end by offering the 25-row sample CSV or Python script in the comments.\n"
            f"- Part 2 (Reply Comment): Short natural reply sharing the sample CSV URL (https://github.com/mk1995/datafusionx-weekly-data-drops/blob/main/drops/{today}-{topic['slug']}/sample_25_rows.csv), Python CLI ({topic['github_repo']}), and Apify Actor ({topic['actor_url']}).\n"
            f"Real stats ONLY:\n{stats_json}"
        ),
        "linkedin_x_post.md": (
            f"Write 1 short LinkedIn post (under 150 words) + 1 three-post X thread sharing concrete numbers from scraping "
            f"{stats['total_records']} {topic['niche_label']} on {today}. Zero emojis, zero buzzwords. Link {topic['github_repo']} and {topic['actor_url']}.\n"
            f"Real stats ONLY:\n{stats_json}"
        ),
    }

    all_passed = True
    for fname, prompt in prompts.items():
        content = generate_with_lint(prompt, fallback[fname])
        out_path = os.path.join(draft_dir, fname)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(content)
        lint = lint_text(content)
        status = "PASS" if lint["passed"] else "WARN"
        print(f"[{status}] {fname}: words={lint['word_count']}, numbers={lint['number_count']}, issues={lint['issues']}")
        if not lint["passed"]:
            all_passed = False

    devto_url = None
    if args.publish_devto and all_passed:
        with open(os.path.join(draft_dir, "article_devto_blog.md"), "r", encoding="utf-8") as f:
            devto_url = publish_devto(f.read())
    elif args.publish_devto and not all_passed:
        print("Skipping Dev.to auto-publish because humanize linter flagged issues.")

    csv_gh_url = f"https://github.com/mk1995/datafusionx-weekly-data-drops/blob/main/drops/{today}-{topic['slug']}/sample_25_rows.csv"
    notify_telegram_drop(topic, stats, draft_dir, cover_path, csv_gh_url, devto_url=devto_url)

    print(f"\nPublic sample -> {drop_dir}")
    print(f"Private drafts -> {draft_dir} (linter_all_passed={all_passed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
