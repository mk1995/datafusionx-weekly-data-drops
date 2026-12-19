"""
Computes real, verifiable summary statistics and exports a clean 25-row sample CSV
from any Apify dataset (Google LSA, Thumbtack, Yelp, Website Enricher, Email
Verifier, Dubizzle, Realtor, Zillow, Instagram, Trustpilot).
"""

import csv
import statistics
from collections import Counter
from typing import Any, Dict, List


def _non_empty(val: Any) -> bool:
    if val is None or val is False:
        return False
    if isinstance(val, str):
        return bool(val.strip())
    if isinstance(val, (list, dict)):
        return len(val) > 0
    return True


def _to_float(val: Any):
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    if isinstance(val, str):
        s = "".join(ch for ch in val if ch.isdigit() or ch == ".")
        try:
            return float(s) if s else None
        except ValueError:
            return None
    return None


def compute_dataset_stats(items: List[dict], actor_slug: str) -> Dict[str, Any]:
    n = len(items)
    if n == 0:
        return {"total_records": 0}

    def pct(count: int) -> float:
        return round((count / n) * 100, 1)

    stats: Dict[str, Any] = {
        "actor_slug": actor_slug,
        "total_records": n,
    }

    # Contact coverage
    with_email = sum(
        1 for it in items
        if _non_empty(it.get("email")) or _non_empty(it.get("public_email")) or _non_empty(it.get("ExtractedEmails")) or _non_empty(it.get("agentEmail"))
    )
    with_phone = sum(
        1 for it in items
        if _non_empty(it.get("phone")) or _non_empty(it.get("contact_phone_number")) or _non_empty(it.get("ExtractedPhones")) or _non_empty(it.get("agentPhone"))
    )
    with_website = sum(1 for it in items if _non_empty(it.get("website")))
    if with_email or with_phone or with_website:
        stats["with_email"] = with_email
        stats["with_email_pct"] = pct(with_email)
        stats["with_phone"] = with_phone
        stats["with_phone_pct"] = pct(with_phone)
        stats["with_website"] = with_website
        stats["with_website_pct"] = pct(with_website)

    # Response time metrics (Google LSA, Thumbtack, Yelp)
    rt_vals = [
        v for v in (_to_float(it.get("response_time_minutes")) for it in items)
        if v is not None and v >= 0
    ]
    if rt_vals:
        slow_30 = sum(1 for v in rt_vals if v >= 30)
        slow_60 = sum(1 for v in rt_vals if v >= 60)
        stats["response_time_measured"] = len(rt_vals)
        stats["median_response_minutes"] = round(statistics.median(rt_vals), 1)
        stats["max_response_minutes"] = round(max(rt_vals), 1)
        stats["slow_30m_plus_count"] = slow_30
        stats["slow_30m_plus_pct"] = round((slow_30 / len(rt_vals)) * 100, 1)
        stats["slow_60m_plus_count"] = slow_60
        stats["slow_60m_plus_pct"] = round((slow_60 / len(rt_vals)) * 100, 1)

    # Ratings & reviews
    ratings = [v for v in (_to_float(it.get("rating") or it.get("reviewScore")) for it in items) if v is not None and v > 0]
    if ratings:
        stats["median_rating"] = round(statistics.median(ratings), 2)
        stats["avg_rating"] = round(statistics.mean(ratings), 2)

    reviews = [v for v in (_to_float(it.get("review_count") or it.get("reviewCount")) for it in items) if v is not None]
    if reviews:
        stats["median_review_count"] = int(statistics.median(reviews))

    # Paid ads / badges / verification
    for flag_key, label in [
        ("is_paid_ad", "paid_ads"),
        ("is_advertiser", "active_advertisers"),
        ("is_google_verified", "google_verified"),
        ("is_top_pro", "top_pros"),
        ("is_running_ads", "running_ads"),
        ("is_safe_to_send", "safe_to_send"),
    ]:
        present = [it for it in items if flag_key in it and it.get(flag_key) is not None]
        if present:
            true_c = sum(1 for it in present if it.get(flag_key) is True)
            stats[f"{label}_count"] = true_c
            stats[f"{label}_pct"] = round((true_c / len(present)) * 100, 1)

    # Missing live chat / booking widget audits
    for audit_key, label in [("has_live_chat", "missing_live_chat"), ("has_online_booking", "missing_online_booking")]:
        present = [it for it in items if audit_key in it and isinstance(it.get(audit_key), bool)]
        if present:
            false_c = sum(1 for it in present if it.get(audit_key) is False)
            stats[f"{label}_count"] = false_c
            stats[f"{label}_pct"] = round((false_c / len(present)) * 100, 1)

    # Ad pixels & CRM/tech stack distributions
    pixel_counter: Counter = Counter()
    crm_counter: Counter = Counter()
    city_counter: Counter = Counter()
    cat_counter: Counter = Counter()
    for it in items:
        for px in (it.get("ad_pixels") or []):
            if px:
                pixel_counter[str(px)] += 1
        for tool in (it.get("crm_and_tools") or []):
            if tool:
                crm_counter[str(tool)] += 1
        if it.get("city"):
            city_norm = str(it["city"]).strip().title()
            if city_norm:
                city_counter[city_norm] += 1
        if it.get("category"):
            cat_counter[str(it["category"]).strip()] += 1

    if pixel_counter:
        stats["top_ad_pixels"] = pixel_counter.most_common(5)
    if crm_counter:
        stats["top_crm_tools"] = crm_counter.most_common(5)
    if city_counter:
        stats["top_cities"] = city_counter.most_common(5)
    if cat_counter:
        stats["top_categories"] = cat_counter.most_common(5)

    # Hires (Thumbtack)
    hires = [v for v in (_to_float(it.get("num_hires")) for it in items) if v is not None]
    if hires:
        stats["median_hires"] = int(statistics.median(hires))
        stats["max_hires"] = int(max(hires))

    # Prices (Real Estate)
    prices = [v for v in (_to_float(it.get("listPrice") or it.get("price(AED)")) for it in items) if v is not None and v > 0]
    if prices:
        stats["median_price"] = int(statistics.median(prices))
        stats["min_price"] = int(min(prices))
        stats["max_price"] = int(max(prices))

    # Email verifier status distribution
    em_statuses = Counter(str(it.get("email_status")).lower() for it in items if it.get("email_status"))
    if em_statuses:
        stats["email_status_breakdown"] = dict(em_statuses)

    return stats


PREFERRED_SAMPLE_COLUMNS = [
    "name", "domain", "username", "fullName", "title", "category",
    "city", "state", "location", "rating", "review_count",
    "response_time", "response_time_minutes", "num_hires",
    "is_paid_ad", "is_advertiser", "is_google_verified", "is_top_pro",
    "has_live_chat", "has_online_booking", "ad_pixels", "crm_and_tools",
    "email", "email_status", "is_safe_to_send", "phone", "website",
    "listPrice", "zestimate", "price(AED)", "size_sqft",
]


def export_sample_csv(items: List[dict], out_path: str, max_rows: int = 25) -> List[str]:
    sample = items[:max_rows]
    if not sample:
        return []
    available = {k for row in sample for k in row.keys()}
    cols = [c for c in PREFERRED_SAMPLE_COLUMNS if c in available]
    if len(cols) < 5:
        for k in sorted(available):
            if k not in cols and len(cols) < 12:
                cols.append(k)

    with open(out_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for row in sample:
            clean = {}
            for c in cols:
                val = row.get(c, "")
                if isinstance(val, list):
                    val = ", ".join(str(x) for x in val[:5])
                elif isinstance(val, dict):
                    val = ""
                clean[c] = val
            w.writerow(clean)
    return cols
