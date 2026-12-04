"""Module A: Read-only Reddit deal discovery & ranking."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from .ledger import SubscriptionLedger
from .models import DealCandidate
from .rotation import ROTATION_SCHEDULE, get_vendor_entry

SUBREDDITS = ("mealkits", "ReadyMeals", "Frugal")
USER_AGENT = "ai-slop-delivery/0.1 (personal-read-only-deal-finder)"

BRAND_KEYWORDS: dict[str, str] = {
    "factor": "Factor",
    "factor75": "Factor",
    "cookunity": "CookUnity",
    "cook unity": "CookUnity",
    "everyplate": "EveryPlate",
    "every plate": "EveryPlate",
    "thistle": "Thistle",
    "home chef": "Home Chef",
    "homechef": "Home Chef",
    "gobble": "Gobble",
    "green chef": "Green Chef",
    "greenchef": "Green Chef",
    "eat clean": "Eat Clean",
    "eatclean": "Eat Clean",
    "hellofresh": "HelloFresh",
    "hello fresh": "HelloFresh",
    "marley spoon": "Marley Spoon",
    "marleyspoon": "Marley Spoon",
}

_PCT_RE = re.compile(r"(\d{2})\s*%\s*off", re.IGNORECASE)
_PER_MEAL_RE = re.compile(r"\$\s*(\d+(?:\.\d{1,2})?)\s*/?\s*(?:per\s+)?(?:meal|serving)", re.IGNORECASE)
_BOX_TOTAL_RE = re.compile(r"(\d+)\s+meals?\s+(?:for|at)\s+\$\s*(\d+(?:\.\d{1,2})?)", re.IGNORECASE)
_CODE_RE = re.compile(
    r"\b(?:promo\s+code|coupon\s+code|code|promo|coupon)\s*[:\-]?\s+(?!(?:code|promo|for|with|off)\b)([A-Z0-9]{4,16})\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s\)\]>\"']+")


def detect_brand(text: str) -> Optional[str]:
    low = text.lower()
    for kw, canonical in BRAND_KEYWORDS.items():
        if kw in low:
            return canonical
    return None


def extract_discount_pct(text: str) -> Optional[int]:
    if "free box" in text.lower():
        return 85
    m = _PCT_RE.search(text)
    return int(m.group(1)) if m else None


def extract_cost_per_meal(text: str) -> tuple[Optional[float], Optional[int]]:
    """Extract (effective_cost_per_meal, box_size) from deal text if present."""
    m_per = _PER_MEAL_RE.search(text)
    if m_per:
        return round(float(m_per.group(1)), 2), None
    m_box = _BOX_TOTAL_RE.search(text)
    if m_box:
        meals = int(m_box.group(1))
        total = float(m_box.group(2))
        if meals > 0:
            return round(total / meals, 2), meals
    return None, None


def extract_promo_code(text: str) -> Optional[str]:
    m = _CODE_RE.search(text)
    return m.group(1).upper() if m else None


def parse_reddit_listing(
    payload: dict[str, Any],
    subreddit: str,
) -> list[DealCandidate]:
    """Parse Reddit JSON listing payload into DealCandidate objects."""
    candidates: list[DealCandidate] = []
    children = payload.get("data", {}).get("children", [])
    for item in children:
        post = item.get("data", {})
        title = post.get("title", "")
        selftext = post.get("selftext", "")
        combined = f"{title}\n{selftext}"
        brand = detect_brand(combined)
        if not brand:
            continue

        discount_pct = extract_discount_pct(combined)
        if discount_pct is not None and discount_pct < 35:
            continue

        urls = _URL_RE.findall(selftext)
        promo_url = post.get("url") or f"https://www.reddit.com{post.get('permalink', '')}"
        for u in urls:
            if "reddit.com" not in u.lower():
                promo_url = u
                break

        created_utc = post.get("created_utc")
        posted_dt = (
            datetime.fromtimestamp(float(created_utc), tz=timezone.utc)
            if created_utc
            else None
        )
        cost_per_meal, box_size = extract_cost_per_meal(combined)
        upvotes = int(post.get("score", 0))
        score = float(discount_pct or 40) + min(upvotes, 100) * 0.1
        if "free box" in combined.lower():
            score += 20.0
        if cost_per_meal is not None:
            score += max(0.0, 12.0 - cost_per_meal) * 2.5

        candidates.append(
            DealCandidate(
                brand=brand,
                promo_code=extract_promo_code(combined),
                promo_url=promo_url,
                title=title[:140],
                source=f"r/{subreddit}",
                discount_pct=discount_pct,
                effective_cost_per_meal=cost_per_meal,
                box_size=box_size,
                score=round(score, 2),
                posted_utc=posted_dt,
            )
        )
    return candidates


def fetch_reddit_deals(
    subreddits: tuple[str, ...] = SUBREDDITS,
    limit: int = 25,
    timeout: float = 15.0,
) -> list[DealCandidate]:
    """Fetch recent posts from meal-kit subreddits (read-only JSON endpoints)."""
    all_candidates: list[DealCandidate] = []
    headers = {"User-Agent": USER_AGENT}
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        for sub in subreddits:
            url = f"https://www.reddit.com/r/{sub}/new.json?limit={limit}"
            try:
                resp = client.get(url)
                resp.raise_for_status()
                all_candidates.extend(parse_reddit_listing(resp.json(), sub))
            except httpx.HTTPError:
                continue
    return sorted(all_candidates, key=lambda c: c.score, reverse=True)


def rank_eligible_deals(
    candidates: list[DealCandidate],
    ledger: SubscriptionLedger,
    parent_spacing_days: int = 21,
) -> list[tuple[DealCandidate, bool, str]]:
    """Annotate candidates with ledger eligibility and put eligible ones first."""
    annotated: list[tuple[DealCandidate, bool, str]] = []
    for cand in candidates:
        entry = get_vendor_entry(cand.brand)
        parent = entry.parent_company if entry else cand.brand
        ok, reason = ledger.check_eligibility(
            cand.brand,
            parent,
            parent_spacing_days=parent_spacing_days,
        )
        annotated.append((cand, ok, reason))

    # Fallback: include baseline rotation entries if Reddit returned nothing for them
    seen_brands = {c.brand.lower() for c, _, _ in annotated}
    for entry in ROTATION_SCHEDULE:
        if entry.week == 12 or entry.vendor_name.lower() in seen_brands:
            continue
        ok, reason = ledger.check_eligibility(
            entry.vendor_name,
            entry.parent_company,
            parent_spacing_days=parent_spacing_days,
        )
        if ok:
            annotated.append(
                (
                    DealCandidate(
                        brand=entry.vendor_name,
                        promo_url=entry.signup_url,
                        title=f"Week {entry.week} Baseline: {entry.target_promo}",
                        source="rotation_schedule",
                        discount_pct=50 if "50%" in entry.target_promo else None,
                        score=30.0,
                    ),
                    True,
                    reason,
                )
            )

    annotated.sort(key=lambda item: (item[1], item[0].score), reverse=True)
    return annotated
