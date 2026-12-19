#!/usr/bin/env python3
"""
Automated linter enforcing the `humanize-writing.skill` checklist.

Scans markdown/text drafts for common AI-writing tells (buzzword clusters,
brochure adjectives, inflated significance, negative parallelism, filler
connectives, em-dash overuse, decorative emojis, chatbot residue, and lack of
concrete numbers).
"""

import re
import sys
from typing import Dict, List

AI_BUZZWORDS = [
    "delve", "tapestry", "testament", "pivotal", "crucial", "vibrant",
    "landscape", "foster", "underscore", "leverage", "showcase", "enduring",
    "seamless", "seamlessly", "robust", "cutting-edge", "game-changer",
    "game-changing", "unlock", "elevate", "comprehensive", "breathtaking",
    "revolutionize", "supercharge", "harness", "empower",
]

PHRASE_RED_FLAGS = [
    r"\ba pivotal moment\b",
    r"\ba testament to\b",
    r"\breflects the broader trend\b",
    r"\bplays a significant role\b",
    r"\bin today's fast-paced\b",
    r"\bit'?s important to note\b",
    r"\bit is worth mentioning\b",
    r"\bno discussion would be complete without\b",
    r"\bmoreover,\b",
    r"\bfurthermore,\b",
    r"\badditionally,\b",
    r"\bin conclusion,\b",
    r"\bin summary,\b",
    r"\bnot just [^.,;\n]{2,50},?\s+but\b",
    r"\bi hope this helps\b",
    r"\bcertainly!\b",
    r"\bof course!\b",
    r"\byou'?re absolutely right\b",
    r"\blet me know if\b",
    r"\bas an ai\b",
]

EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]+"
)

HUMANIZE_SYSTEM_PROMPT = """You are a practical data engineer and indie SaaS builder writing about real scraped datasets and B2B lead-gen tools you built on Apify.

STRICT WRITING RULES (humanize-writing checklist):
1. Lead with real numbers, counts, percentages, field names, and concrete findings from the supplied dataset stats. Never invent numbers or quotes.
2. Write plainly: say the thing, then stop. Mix short and medium sentences. Let a short sentence stand on its own.
3. NEVER use AI buzzwords or brochure words: delve, tapestry, testament, pivotal, crucial, vibrant, landscape, foster, underscore, leverage, showcase, enduring, seamless, robust, cutting-edge, game-changer, unlock, elevate, comprehensive, supercharge, harness, empower.
4. NEVER use inflated significance ("reflects a broader trend", "plays a significant role"), filler connectives ("Moreover,", "Furthermore,", "Additionally,"), editorial asides ("It's important to note", "Worth mentioning"), or section-ending summaries ("In summary,", "In conclusion,", "Overall,").
5. NEVER use negative parallelism ("Not just X, but Y", "It's not X, it's Y"). Say Y directly.
6. Avoid reflexive triplets ("fast, simple, and reliable"). Use 2 or 4 items, or just state the specific fact.
7. Use at most 1–2 em dashes in the entire piece. Prefer commas, periods, or parentheses.
8. Use sentence-case headings (e.g., "## How we pulled the numbers", NOT "## How We Pulled The Numbers").
9. ZERO decorative emojis anywhere in the text.
10. ZERO chatbot residue ("Here is...", "I hope this helps", "Let me know if...").
11. Sound like a builder sharing real field notes with peers — include one honest caveat or edge case from the data (for example, missing websites, empty emails, or filtering tradeoffs).
"""


def strip_code_and_frontmatter(text: str) -> str:
    # Remove YAML frontmatter
    cleaned = re.sub(r"^---\n[\s\S]*?\n---\n", "", text.strip())
    # Remove fenced code blocks
    cleaned = re.sub(r"```[\s\S]*?```", "", cleaned)
    # Remove inline code
    cleaned = re.sub(r"`[^`]+`", "", cleaned)
    # Remove markdown URLs so slug tokens don't trigger buzzwords
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    return cleaned


def lint_text(text: str) -> Dict[str, object]:
    prose = strip_code_and_frontmatter(text)
    lower = prose.lower()
    words = re.findall(r"\b[a-zA-Z0-9'-]+\b", prose)
    word_count = len(words)
    issues: List[str] = []

    # 1. Buzzword check
    found_buzz = []
    for bw in AI_BUZZWORDS:
        if re.search(rf"\b{re.escape(bw)}\b", lower):
            found_buzz.append(bw)
    if found_buzz:
        issues.append(f"AI/brochure words found: {', '.join(found_buzz)}")

    # 2. Phrase red flags
    for pat in PHRASE_RED_FLAGS:
        m = re.search(pat, lower)
        if m:
            issues.append(f"AI phrase pattern found: '{m.group(0)}'")

    # 3. Em-dash overuse (>2 per 500 words)
    em_dashes = prose.count("—")
    max_em = max(2, int((word_count / 500) * 2) + 1)
    if em_dashes > max_em:
        issues.append(f"Too many em dashes ({em_dashes} > allowed {max_em})")

    # 4. Decorative emojis
    emojis = EMOJI_RE.findall(prose)
    if emojis:
        issues.append(f"Decorative emojis found: {''.join(emojis[:6])}")

    # 5. Concrete numbers density (at least 3 numbers in piece)
    nums = re.findall(r"\b\d+(?:\.\d+)?%?\b", prose)
    if word_count >= 120 and len(nums) < 3:
        issues.append(f"Too few concrete numbers/facts ({len(nums)} found in {word_count} words)")

    return {
        "passed": len(issues) == 0,
        "word_count": word_count,
        "number_count": len(nums),
        "em_dashes": em_dashes,
        "issues": issues,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python humanize_linter.py <file.md> [...]")
        sys.exit(1)
    all_ok = True
    for p in sys.argv[1:]:
        with open(p, "r", encoding="utf-8") as f:
            res = lint_text(f.read())
        status = "PASS" if res["passed"] else "FAIL"
        print(f"[{status}] {p} (words={res['word_count']}, nums={res['number_count']}, em_dashes={res['em_dashes']})")
        for iss in res["issues"]:
            print(f"  - {iss}")
        if not res["passed"]:
            all_ok = False
    sys.exit(0 if all_ok else 1)
