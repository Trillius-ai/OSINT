"""Conservative headline similarity and traceable publisher evidence.

Presence of reports, known publishers or matching headlines is not a fact check.
"""
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .news import report_reference, title_key

TRUSTED = {"reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "lusa.pt", "publico.pt",
           "observador.pt", "expresso.pt", "dn.pt", "jn.pt", "rtp.pt", "sicnoticias.pt",
           "aljazeera.com", "theguardian.com", "nytimes.com", "washingtonpost.com",
           "economist.com", "ft.com", "bloomberg.com", "afp.com", "efe.com", "dpa.com",
           "un.org", "who.int", "nato.int", "europa.eu"}
STOP = set("the a an of to in on for and or with at by from as is are was were be been "
           "o a os as de do da dos das em no na nos nas por pelo pela para com sem que e ou um uma".split())
AGENCY = re.compile(r"^(Reuters|AFP|AP|Lusa|EFE)\s*[:–—-]|\((Reuters|AFP|AP|Lusa|EFE)\)", re.I)


def _words(title):
    return {w for w in re.findall(r"[^\W\d_]{4,}|\d+", title_key(title)) if w not in STOP}


def _source(n):
    # Prefer the citation's actual host. A supplied domain label alone is not
    # evidence of the article's origin; retain it only when no URL is given.
    try:
        dom = urlsplit(n.get("url") or "").hostname or n.get("domain") or ""
    except ValueError:
        return ""
    dom = str(dom).lower().strip().rstrip(".").removeprefix("www.")
    for base in sorted(TRUSTED, key=len, reverse=True):
        if dom == base or dom.endswith("." + base):
            return "bbc.com" if base == "bbc.co.uk" else base
    return dom


def _timestamp(row):
    raw = row.get("published") or row.get("observed")
    if not isinstance(raw, str):
        return None
    try:
        if re.fullmatch(r"\d{8}T\d{6}Z", raw):
            parsed = datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        else:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc)
    except ValueError:
        return None


def _similar(a, b, aw, bw):
    ta, tb = _timestamp(a), _timestamp(b)
    if ta and tb and abs((ta - tb).total_seconds()) > 36 * 3600:
        return False
    if title_key(a.get("title")) == title_key(b.get("title")) and aw:
        return True
    common = len(aw & bw)
    return common >= 3 and common / max(1, len(aw | bw)) >= 0.6


def _evidence(row, relation):
    ref = report_reference(row)
    if not ref:
        return None
    attribution = AGENCY.search(str(row.get("title") or ""))
    return {**ref, "publisher": _source(row), "relation": relation,
            "agency_attribution": next((g for g in attribution.groups() if g), None) if attribution else None}


def score_news(news):
    """Complete-link clusters prevent chaining through a single bridge title."""
    words = [_words(n.get("title", "")) for n in news]
    groups = []
    for i, row in enumerate(news):
        group = next((g for g in groups if all(_similar(row, news[j], words[i], words[j]) for j in g)), None)
        if group is None:
            groups.append([i])
        else:
            group.append(i)
    for group in groups:
        key = min((title_key(news[j].get("title")) + "|" + str(news[j].get("url") or "")
                   + "|" + str(news[j].get("published") or (news[j].get("observed") if not news[j].get("url") else "") or "")) for j in group)
        story_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        for i in group:
            n = news[i]
            own = _source(n)
            publishers, evidence, seen = set(), [], set()
            main = report_reference(n)
            if main:
                seen.add(main["url"])
                n.update(published=main["published"], observed=main["observed"])
            duplicates = 0
            for j in group:
                for candidate in [news[j], *(news[j].get("alternate_reports") or [])[:8]]:
                    if candidate is n:
                        continue
                    duplicate = title_key(candidate.get("title")) == title_key(n.get("title"))
                    ref = _evidence(candidate, "same_title" if duplicate else "similar_title")
                    if ref and ref["url"] in seen:
                        continue
                    other = _source(candidate)
                    if other and own and other != own:
                        publishers.add(other)
                    if duplicate:
                        duplicates += 1
                    if ref:
                        seen.add(ref["url"])
                        if len(evidence) < 8:
                            evidence.append(ref)
            n.update(story_id=story_id, publisher=own, corroboration=len(publishers),
                     related_publishers=sorted(publishers), related_reports=evidence,
                     duplicate_title_count=duplicates, trusted=own in TRUSTED,
                     credibility="fonte conhecida" if own in TRUSTED else "fonte não catalogada",
                     verification="não verificada", independent_confirmation=None)
    return news
