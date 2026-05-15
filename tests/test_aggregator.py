from datetime import date, datetime
import unittest

from email_to_wechat.aggregator import CandidateAggregator, normalize_url
from email_to_wechat.models import SourceCandidate


class CandidateAggregatorTests(unittest.TestCase):
    def test_filters_window_noise_duplicates_and_used_urls(self):
        used = {normalize_url("https://example.com/used?utm_source=x")}
        candidates = [
            SourceCandidate("hackernews", "OpenAI releases agent SDK", "AI developer tooling", "https://example.com/a?utm_source=x", datetime(2026, 5, 12), 50),
            SourceCandidate("hackernews", "OpenAI releases agent SDK!", "duplicate", "https://example.com/a", datetime(2026, 5, 12), 40),
            SourceCandidate("github", "Sponsored webinar", "Register now", "https://example.com/ad", datetime(2026, 5, 12), 100),
            SourceCandidate("arxiv", "Outside window", "AI paper", "https://example.com/old", datetime(2026, 5, 10), 100),
            SourceCandidate("hackernews", "Already used", "AI", "https://example.com/used", datetime(2026, 5, 12), 100),
            SourceCandidate("github", "Bitcoin treasury company", "Market signal", "https://example.com/b", datetime(2026, 5, 13), 20),
        ]

        result = CandidateAggregator(is_used_url=lambda url: url in used).aggregate(
            candidates,
            date_from=date(2026, 5, 12),
            date_to=date(2026, 5, 14),
        )

        self.assertEqual([item.title for item in result], ["OpenAI releases agent SDK", "Bitcoin treasury company"])
        self.assertEqual(result[0].category_hint, "ai")
        self.assertEqual(result[1].category_hint, "money")

    def test_include_used_allows_reprocessing(self):
        result = CandidateAggregator(is_used_url=lambda url: True).aggregate(
            [SourceCandidate("hackernews", "OpenAI model", "AI", "https://example.com/a")]
        )
        included = CandidateAggregator(is_used_url=lambda url: True).aggregate(
            [SourceCandidate("hackernews", "OpenAI model", "AI", "https://example.com/a")],
            include_used=True,
        )

        self.assertEqual(result, [])
        self.assertEqual(len(included), 1)

    def test_selects_by_section_quota_before_leftover_score(self):
        candidates = [
            SourceCandidate("github_ai", "Huge generic repo", "AI", "https://example.com/generic", datetime(2026, 5, 12), 5000, "ai", section_hint="ai"),
            SourceCandidate("github_ai", "Second AI repo", "AI", "https://example.com/ai2", datetime(2026, 5, 12), 2000, "ai", section_hint="ai"),
            SourceCandidate("money_market", "NASDAQ snapshot", "market", "https://example.com/qqq", datetime(2026, 5, 12), 30, "money", section_hint="money", content_type="market_snapshot"),
            SourceCandidate("knowledge_cards", "What is yield curve", "macro lesson", "", datetime(2026, 5, 12), 8, "money", section_hint="money", evergreen=True),
        ]

        result = CandidateAggregator(section_quotas={"ai": 1, "money": 2, "other": 0}).aggregate(candidates)

        self.assertEqual([item.title for item in result], ["Huge generic repo", "NASDAQ snapshot", "What is yield curve", "Second AI repo"])
        self.assertEqual(result[0].selection_reason.startswith("selected for ai"), True)

    def test_filters_used_stable_keys_but_keeps_market_snapshots(self):
        candidates = [
            SourceCandidate("knowledge_cards", "Yield curve", "macro", "", datetime(2026, 5, 12), 8, "money", metadata={"stable_key": "knowledge:yield_curve"}, section_hint="money", evergreen=True, content_type="knowledge"),
            SourceCandidate("money_market", "NASDAQ snapshot", "market", "https://example.com/qqq", datetime(2026, 5, 12), 30, "money", section_hint="money", content_type="market_snapshot"),
        ]

        aggregator = CandidateAggregator(is_used_key=lambda key, cooldown_days=None: key == "knowledge:yield_curve")
        result = aggregator.aggregate(candidates)

        self.assertEqual([item.title for item in result], ["NASDAQ snapshot"])
        self.assertEqual(aggregator.last_dedupe_report[0]["reason"], "used_key")

    def test_keeps_knowledge_and_market_context_outside_news_window(self):
        candidates = [
            SourceCandidate("knowledge_cards", "Yield curve", "macro", "", datetime(2026, 5, 15), 8, "money", metadata={"stable_key": "knowledge:yield_curve"}, section_hint="money", evergreen=True, content_type="knowledge"),
            SourceCandidate("money_market", "NASDAQ snapshot", "market", "https://example.com/qqq", datetime(2026, 5, 15), 30, "money", section_hint="money", content_type="market_snapshot"),
        ]

        aggregator = CandidateAggregator(section_quotas={"ai": 0, "money": 2, "other": 0})
        result = aggregator.aggregate(
            candidates,
            date_from=date(2026, 5, 11),
            date_to=date(2026, 5, 14),
        )

        self.assertEqual([item.title for item in result], ["NASDAQ snapshot", "Yield curve"])
        self.assertEqual(aggregator.last_dedupe_report, [])


if __name__ == "__main__":
    unittest.main()
