"""
NAV scraper for Canadian mutual funds via Globe and Mail.
URL pattern:  https://www.theglobeandmail.com/investing/markets/funds/{CODE}.CF/
"""

import random
import time
import logging
import re
from typing import Optional

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_BASE_URL = "https://www.theglobeandmail.com/investing/markets/funds/{code}.CF/"

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4_1) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4.1 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36 Edg/123.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]


def _build_headers() -> dict:
    return {
        "User-Agent": random.choice(_USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-CA,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "DNT": "1",
    }


def fetch_nav(fund_code: str, retries: int = 3, backoff: float = 2.0) -> Optional[float]:
    """
    Scrape the current NAV for a Fundserv fund code from Globe and Mail.

    Returns the NAV as a float, or None if unavailable (so the caller loop
    can continue without crashing).
    """
    url = _BASE_URL.format(code=fund_code.upper())

    for attempt in range(1, retries + 1):
        try:
            # Polite delay: 1–3 s between requests to avoid rate limiting
            time.sleep(random.uniform(1.0, 3.0))

            resp = requests.get(
                url,
                headers=_build_headers(),
                timeout=15,
                allow_redirects=True,
            )
            resp.raise_for_status()

            nav = _parse_nav(resp.text, fund_code)
            if nav is not None:
                logger.info("[scraper] %s → NAV %.4f", fund_code, nav)
                return nav

            logger.warning("[scraper] %s – NAV not found in page (attempt %d/%d)", fund_code, attempt, retries)

        except requests.exceptions.HTTPError as exc:
            logger.warning("[scraper] %s – HTTP %s (attempt %d/%d)", fund_code, exc.response.status_code, attempt, retries)
        except requests.exceptions.ConnectionError:
            logger.warning("[scraper] %s – connection error (attempt %d/%d)", fund_code, attempt, retries)
        except requests.exceptions.Timeout:
            logger.warning("[scraper] %s – timeout (attempt %d/%d)", fund_code, attempt, retries)
        except Exception as exc:  # noqa: BLE001
            logger.error("[scraper] %s – unexpected error: %s", fund_code, exc)
            return None  # don't retry on unexpected errors

        if attempt < retries:
            time.sleep(backoff * attempt)

    logger.error("[scraper] %s – all %d attempts failed, returning None", fund_code, retries)
    return None


def _parse_nav(html: str, fund_code: str) -> Optional[float]:
    """
    Extract NAV from Globe and Mail fund page HTML.

    The page embeds price data in a <script> JSON blob and also in
    visible span/div elements.  We try multiple strategies so the
    scraper degrades gracefully when the layout changes.
    """
    soup = BeautifulSoup(html, "html.parser")

    # Strategy 1 – structured JSON-LD or inline data attribute
    for tag in soup.find_all("script", type="application/ld+json"):
        text = tag.string or ""
        m = re.search(r'"price"\s*:\s*"?([\d.]+)"?', text)
        if m:
            return _safe_float(m.group(1))

    # Strategy 2 – look for the canonical price span used by G&M
    for selector in [
        'span[class*="price"]',
        'div[class*="quote-price"]',
        'span[class*="lastPrice"]',
        'td[class*="nav"]',
    ]:
        el = soup.select_one(selector)
        if el and el.get_text(strip=True):
            val = _safe_float(re.sub(r"[^\d.]", "", el.get_text(strip=True)))
            if val:
                return val

    # Strategy 3 – scan page text for patterns like "NAV  12.3456"
    text = soup.get_text(" ")
    m = re.search(r"(?:NAV|Net Asset Value)[^\d]*([\d]{1,4}\.\d{2,6})", text, re.IGNORECASE)
    if m:
        return _safe_float(m.group(1))

    # Strategy 4 – any dollar amount that looks plausible for a mutual fund NAV
    # (between $1 and $999, with at least 2 decimal places)
    candidates = re.findall(r"\b(\d{1,3}\.\d{2,6})\b", text)
    plausible = [_safe_float(c) for c in candidates if _safe_float(c) and 1.0 <= _safe_float(c) <= 999.0]
    if plausible:
        # Return the most-frequently-occurring value (likely the real price)
        from collections import Counter
        return Counter(plausible).most_common(1)[0][0]

    return None


def _safe_float(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
