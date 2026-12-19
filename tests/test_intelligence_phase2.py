import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from osint_mundo import intelligence
from osint_mundo.credibility import score_news
from osint_mundo.news import merge_news, prune_cached_news, report_reference, safe_url


def row(title, domain, suffix="story", **kwargs):
    return {"title": title, "domain": domain, "url": f"https://{domain}/{suffix}", **kwargs}


class EvidenceTests(unittest.TestCase):
    def test_exact_copies_keep_one_index_row_and_preserve_sources(self):
        a = row("Markets decline after inflation report", "bbc.com")
        b = row("Markets decline after inflation report", "example.org")
        merged = merge_news([a, b], [])
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(merged[0]["alternate_reports"]), 1)
        scored = score_news(merged)[0]
        self.assertEqual(scored["corroboration"], 1)
        self.assertEqual(scored["related_reports"][0]["relation"], "same_title")
        self.assertIsNone(scored["independent_confirmation"])
        self.assertEqual(scored["verification"], "não verificada")
        # Merging cached rows repeatedly cannot multiply exact references.
        self.assertEqual(len(merge_news(merged, merged)[0]["alternate_reports"]), 1)

    def test_domain_spoof_uses_url_host(self):
        n = score_news([row("Markets decline after inflation report", "evil.example") | {"domain": "bbc.com"}])[0]
        self.assertFalse(n["trusted"])
        self.assertEqual(n["publisher"], "evil.example")

    def test_known_alias_not_counted_as_another_publisher(self):
        title = "Markets decline after inflation report"
        n = score_news(merge_news([row(title, "bbc.com"), row(title, "news.bbc.co.uk")], []))[0]
        self.assertEqual(n["corroboration"], 0)
        self.assertEqual(n["duplicate_title_count"], 1)

    def test_unrelated_or_far_apart_not_grouped(self):
        a = row("Government announces new education funding", "bbc.com", published="2026-01-01T00:00:00Z")
        b = row(a["title"], "example.org", published="2026-01-05T00:00:00Z")
        c = row("Government announces healthcare reform", "example.net")
        result = score_news([a, b, c])
        self.assertTrue(all(n["corroboration"] == 0 for n in result))

    def test_complete_link_prevents_transitive_grouping(self):
        a = row("alpha beta gamma delta index", "one.example")
        b = row("alpha beta gamma delta markets", "two.example")
        c = row("beta gamma delta markets funds", "three.example")
        result = score_news([a, b, c])
        self.assertEqual(result[0]["story_id"], result[1]["story_id"])
        self.assertNotEqual(result[0]["story_id"], result[2]["story_id"])

    def test_legacy_observed_date_is_not_publication(self):
        ref = report_reference(row("Title", "example.org", published="20261219T121500Z"))
        self.assertIsNone(ref["published"])
        self.assertEqual(ref["observed"], "20261219T121500Z")

    def test_cache_article_expires_despite_fresh_batch(self):
        now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
        old = row("Old", "example.org", observed="2026-12-17T12:00:00Z")
        recent = row("Recent", "example.org", "recent", observed="2026-12-19T10:00:00Z")
        self.assertEqual([r["title"] for r in prune_cached_news([old, recent], now.timestamp(), now)], ["Recent"])

    def test_unsafe_urls_rejected(self):
        for url in (None, 42, "https://user@example.com", "https://@example.com", "javascript:alert(1)"):
            self.assertFalse(safe_url(url))


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.news = score_news([row("Markets decline after inflation report", "bbc.com")])
        self.items = intelligence.evidence_items(self.news)

    def test_observation_refresh_does_not_invalidate_model(self):
        first = score_news([row("Markets decline after inflation report", "bbc.com", observed="2026-01-01T00:00:00Z")])
        latest = score_news([row("Markets decline after inflation report", "bbc.com", observed="2026-01-01T00:30:00Z")])
        snapshot = {"intelligence": intelligence.fallback(intelligence.evidence_items(first), "experimental")}
        intelligence.invalidate_intelligence(snapshot, latest)
        self.assertEqual(snapshot["intelligence"]["status"], "experimental")
        self.assertEqual(snapshot["intelligence"]["headlines"][0]["observed"], "2026-01-01T00:30:00Z")

    def test_valid_structured_claim_and_uncertainty(self):
        raw = json.dumps({"claims": [{"text": "A manchete relata uma queda.", "refs": [1]}],
                          "uncertainties": [{"text": "Não confirmada.", "refs": [1]}]})
        self.assertEqual(len(intelligence._validate(raw, self.items)["claims"]), 1)

    def test_unknown_reference_and_boolean_rejected(self):
        for ref in (0, 2, True, "1"):
            with self.assertRaises(ValueError):
                intelligence._validate(json.dumps({
                    "claims": [{"text": "Alegação.", "refs": [ref]}],
                    "uncertainties": [{"text": "Incerto.", "refs": [1]}]}), self.items)

    def test_empty_and_unstructured_rejected(self):
        for raw in ('{}', '"arbitrary"', '{"claims":[],"uncertainties":[]}'):
            with self.assertRaises(ValueError):
                intelligence._validate(raw, self.items)

    def test_snapshot_changed_discards_previous_claims(self):
        snapshot = {"intelligence": intelligence.fallback(self.items)}
        snapshot["intelligence"]["claims"] = [{"text": "OLD", "refs": [1]}]
        intelligence.invalidate_intelligence(snapshot, [])
        self.assertFalse(snapshot["intelligence"]["claims"])
        self.assertFalse(snapshot["intelligence"]["headlines"])

    def test_failed_model_uses_fallback_without_stale_text(self):
        snapshot = {"news": self.news, "intelligence": intelligence.fallback(self.items)}
        with patch.object(intelligence, "state", snapshot), patch.object(intelligence, "analyse", side_effect=ValueError):
            last = intelligence.refresh_intelligence("http://local", "model", None)
        self.assertIsNone(last)
        self.assertEqual(snapshot["intelligence"]["status"], "unavailable")
        self.assertEqual(snapshot["intelligence"]["claims"], [])
        self.assertTrue(snapshot["intelligence"]["headlines"][0]["url"].startswith("https://"))

    def test_late_result_is_not_published(self):
        snapshot = {"news": self.news}
        def late(*args):
            snapshot["news"] = []
            intelligence.invalidate_intelligence(snapshot, [])
            return intelligence.fallback(self.items, "experimental")
        with patch.object(intelligence, "state", snapshot), patch.object(intelligence, "analyse", side_effect=late):
            intelligence.refresh_intelligence("http://local", "model", None)
        self.assertFalse(snapshot["intelligence"]["headlines"])

    def test_model_returns_structured_references(self):
        output = {"claims": [{"text": "Alegação.", "refs": [1]}],
                  "uncertainties": [{"text": "Incerto.", "refs": [1]}]}
        class Reply:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size):
                return json.dumps({"done": True, "response": json.dumps(output)}).encode()
        with patch.object(intelligence.urllib.request, "build_opener") as opener:
            opener.return_value.open.return_value = Reply()
            result = intelligence.analyse(self.news, "http://ollama:11434", "local-model")
            payload = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual(result["status"], "experimental")
        self.assertEqual(result["claims"][0]["refs"], [1])
        self.assertEqual(payload["format"], intelligence.SCHEMA)
        self.assertNotIn("https://", payload["prompt"])


if __name__ == "__main__":
    unittest.main()
