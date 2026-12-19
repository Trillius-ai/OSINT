"""Categorias de manchetes e fallback RSS."""
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree

CATS = {
    "Conflito": r"war|conflict|attack|missile|drone|ceasefire|invasion|troops|bomb|airstrike|guerra|ataque",
    "Política": r"election|president|government|minister|parliament|coup|summit|sanction|elei|governo",
    "Desastre": r"earthquake|flood|storm|hurricane|wildfire|tsunami|volcano|drought|sismo|incêndio|cheia",
    "Economia": r"oil|gas|market|inflation|trade|tariff|bank|petróleo|mercado|inflação",
    "Humanitário": r"refugee|famine|aid|hunger|displaced|humanitarian|refugiado|fome|ajuda",
}

# Feeds RSS de recurso: fonte primária enquanto o GDELT DOC estiver
# limitado (429), para as manchetes não ficarem horas em cache stale.
RSS_FEEDS = [
    ("https://www.aljazeera.com/xml/rss/all.xml", "aljazeera.com"),
    ("https://news.un.org/feed/subscribe/en/news/all/rss.xml", "news.un.org"),
    ("https://feeds.bbci.co.uk/news/world/rss.xml", "bbc.com"),
]


def categorize(title):
    for cat, pat in CATS.items():
        if re.search(r"\b(?:" + pat + r")\w*\b", title, re.I):
            return cat
    return "Geral"


def parse_rss(xml, domain, limit=20):
    """Itens de um feed RSS -> manchetes no formato do estado."""
    out = []
    root = ElementTree.fromstring(xml)
    now = datetime.now(timezone.utc)
    for item in root.findall(".//item")[:limit]:
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        if not title or not safe_url(url):
            continue
        published = None
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            pass
        if published and not now - timedelta(days=1) <= published <= now + timedelta(minutes=10):
            continue
        out.append({"title": title, "url": url, "domain": domain, "country": "",
                    "cat": categorize(title), "published": published.isoformat() if published else None,
                    "observed": now.isoformat(), "collector": "rss"})
    return out


def safe_url(url):
    if not isinstance(url, str) or len(url) > 4096:
        return False
    try:
        p = urlsplit(url)
        return p.scheme in ("http", "https") and bool(p.hostname) and p.username is None and p.password is None
    except ValueError:
        return False


def title_key(title):
    """Normalize text, without removing negation or numbers."""
    return " ".join(unicodedata.normalize("NFKC", str(title or "")).casefold().split())


def report_reference(row):
    """A bounded citation, without embedded HTML or recursive references."""
    url = row.get("url")
    if not safe_url(url):
        return None
    p = urlsplit(url)
    published, observed = row.get("published"), row.get("observed")
    # Legacy cached GDELT seendate was stored as published.
    if isinstance(published, str) and re.fullmatch(r"\d{8}T\d{6}Z", published):
        observed, published = observed or published, None
    return {"title": str(row.get("title") or "")[:500],
            "url": urlunsplit((p.scheme, p.netloc, p.path, p.query, "")),
            "domain": str(row.get("domain") or "")[:200],
            "published": published, "observed": observed,
            "collector": row.get("collector")}


def merge_news(primary, secondary, limit=60):
    """Keep one visible row per title, with links to exact-title copies.

    Do not increase the count used by the legacy risk index for copies of a
    headline. Preserve alternate publication links, bounded per visible row.
    """
    seen, out = {}, []
    for n in list(primary) + list(secondary):
        key = title_key(n.get("title"))
        if not key:
            continue
        if key not in seen:
            if len(out) >= limit:
                continue
            row = dict(n)
            row["alternate_reports"] = []
            seen[key] = row
            out.append(row)
        row = seen[key]
        main = report_reference(row)
        known = {r["url"] for r in row["alternate_reports"]}
        if main:
            known.add(main["url"])
        for ref in [n, *(n.get("alternate_reports") or [])[:8]]:
            report = report_reference(ref)
            if report and report["url"] not in known and len(row["alternate_reports"]) < 8:
                row["alternate_reports"].append(report)
                known.add(report["url"])
    return out


def prune_cached_news(rows, fetched_at, now=None):
    """Expire individual cached reports, even when RSS refreshes the batch."""
    now = now or datetime.now(timezone.utc)
    try:
        fallback = datetime.fromtimestamp(fetched_at, timezone.utc) if fetched_at else None
    except (ValueError, OverflowError, TypeError, OSError):
        fallback = None

    def recent(row):
        ref = report_reference(row)
        if not ref:
            return None
        raw = ref["published"] or ref["observed"]
        try:
            if isinstance(raw, str) and re.fullmatch(r"\d{8}T\d{6}Z", raw):
                ts = datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            elif isinstance(raw, str):
                ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                ts = ts.replace(tzinfo=ts.tzinfo or timezone.utc)
            else:
                ts = fallback
        except ValueError:
            ts = fallback
        if ts is None or not now - timedelta(days=1) <= ts <= now + timedelta(minutes=10):
            return None
        if not ref["observed"] and not ref["published"]:
            ref["observed"] = ts.isoformat()  # legacy batch observation, not publication
        return ref

    out = []
    for row in rows[:60]:
        primary = recent(row)
        if primary:
            refs = [recent(r) for r in (row.get("alternate_reports") or [])[:8]]
            out.append({**row, **primary, "alternate_reports": [r for r in refs if r]})
    return out
