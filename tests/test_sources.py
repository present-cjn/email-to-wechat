import json
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import Mock, patch

from email_to_wechat.config import AppConfig, SourceConfig
from email_to_wechat.sources import (
    ArxivSource,
    GitHubSearchSource,
    HackerNewsAISource,
    HackerNewsSource,
    KnowledgeCardSource,
    MarketSnapshotSource,
    MultiSourceFetcher,
    RSSSource,
    SourceFetchError,
    classify_money_topics,
)


def response_with(body):
    response = Mock()
    response.read.return_value = body.encode("utf-8")
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=None)
    return response


class SourceTests(unittest.TestCase):
    def test_hacker_news_source_fetches_story_candidates(self):
        responses = [
            response_with(json.dumps([1, 2])),
            response_with(json.dumps({"id": 1, "type": "story", "title": "OpenAI model news", "url": "https://example.com/ai", "time": 1778544000, "score": 120, "descendants": 30})),
            response_with(json.dumps({"id": 2, "type": "job", "title": "Hiring", "time": 1778544000})),
        ]

        with patch("urllib.request.urlopen", side_effect=responses):
            candidates = HackerNewsSource().fetch(date_from=date(2026, 5, 12), date_to=date(2026, 5, 13), limit=2)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].source, "hackernews")
        self.assertEqual(candidates[0].score, 120)
        self.assertIn("Hacker News 热门讨论", candidates[0].summary)
        self.assertEqual(candidates[0].metadata["hn_url"], "https://news.ycombinator.com/item?id=1")
        self.assertEqual(candidates[0].section_hint, "ai")

    def test_hacker_news_ai_source_filters_non_ai_titles(self):
        responses = [
            response_with(json.dumps([1, 2])),
            response_with(json.dumps({"id": 1, "type": "story", "title": "OpenAI model news", "url": "https://example.com/ai", "time": 1778544000, "score": 120, "descendants": 30})),
            response_with(json.dumps({"id": 2, "type": "story", "title": "Local domain setup", "url": "https://example.com/domain", "time": 1778544000, "score": 80, "descendants": 10})),
        ]

        with patch("urllib.request.urlopen", side_effect=responses):
            candidates = HackerNewsAISource().fetch(date_from=date(2026, 5, 12), date_to=date(2026, 5, 13), limit=2)

        self.assertEqual([item.title for item in candidates], ["OpenAI model news"])

    def test_arxiv_source_parses_atom_entries(self):
        xml = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>https://arxiv.org/abs/2605.00001</id>
            <title>Agentic AI Systems</title>
            <summary> New benchmark for agents. </summary>
            <published>2026-05-12T08:00:00Z</published>
          </entry>
        </feed>"""

        with patch("urllib.request.urlopen", return_value=response_with(xml)):
            candidates = ArxivSource().fetch(date_from=date(2026, 5, 12), date_to=date(2026, 5, 13), limit=5)

        self.assertEqual(candidates[0].category_hint, "ai")
        self.assertEqual(candidates[0].section_hint, "ai")
        self.assertEqual(candidates[0].url, "https://arxiv.org/abs/2605.00001")
        self.assertIn("arXiv 论文摘要", candidates[0].summary)

    def test_github_source_parses_search_results(self):
        body = json.dumps(
            {
                "items": [
                    {
                        "full_name": "owner/ai-tool",
                        "description": "AI coding tool",
                        "html_url": "https://github.com/owner/ai-tool",
                        "created_at": "2026-05-12T02:00:00Z",
                        "stargazers_count": 99,
                        "language": "Python",
                    }
                ]
            }
        )

        with patch("urllib.request.urlopen", return_value=response_with(body)):
            candidates = GitHubSearchSource().fetch(date_from=date(2026, 5, 12), date_to=date(2026, 5, 13), limit=5)

        self.assertEqual(candidates[0].source, "github_ai")
        self.assertEqual(candidates[0].metadata["language"], "Python")
        self.assertIn("stars：99", candidates[0].summary)
        self.assertEqual(candidates[0].section_hint, "ai")

    def test_market_snapshot_source_parses_stooq_and_coingecko(self):
        stooq_csv = "Symbol,Date,Time,Open,High,Low,Close,Volume\nQQQ.US,2026-05-12,22:00:00,100,101,99,101,1000\n"
        coingecko = json.dumps({"bitcoin": {"usd": 65000, "usd_24h_change": 1.23}})

        with patch("urllib.request.urlopen", side_effect=[response_with(stooq_csv), response_with(coingecko)]):
            candidates = MarketSnapshotSource(symbols=["qqq.us"], coingecko_ids=["bitcoin"]).fetch(limit=5)

        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0].section_hint, "money")
        self.assertIn("纳指100ETF", candidates[0].title)
        self.assertEqual(candidates[0].metadata["label"], "纳指100ETF(QQQ)")
        self.assertEqual(candidates[0].metadata["price"], "101")
        self.assertIn("相对开盘约变化", candidates[0].metadata["change_text"])
        self.assertEqual(candidates[1].source, "coingecko")
        self.assertIn("Web3", candidates[1].summary)
        self.assertEqual(candidates[1].metadata["label"], "BITCOIN")
        self.assertEqual(candidates[1].metadata["price"], "65000")

    def test_money_topic_classifier_separates_macro_company_and_web3(self):
        self.assertIn("macro", classify_money_topics("Fed inflation and treasury yields"))
        self.assertIn("company_finance", classify_money_topics("Startup raises funding at higher valuation"))
        self.assertIn("web3", classify_money_topics("Bitcoin ETF and stablecoin regulation"))
        self.assertEqual(classify_money_topics("AI agent workflow tool"), [])

    def test_knowledge_cards_create_evergreen_money_and_ai_candidates(self):
        candidates = KnowledgeCardSource().fetch(limit=10)

        self.assertTrue(any(item.section_hint == "money" and item.evergreen for item in candidates))
        self.assertTrue(any(item.section_hint == "ai" and item.evergreen for item in candidates))
        self.assertTrue(all(item.published_at is None for item in candidates))

    def test_knowledge_cards_load_from_json_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "knowledge_cards.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(
                    [
                        {
                            "id": "money:test-card",
                            "section": "money",
                            "title": "测试知识卡",
                            "summary": "解释一个金融概念。",
                            "tags": ["macro"],
                            "source_type": "book",
                            "source_title": "Test Book",
                            "author_or_creator": "Test Author",
                            "source_year": "2026",
                            "quote": "short quote",
                            "note": "用于测试。",
                            "weight": 9.5,
                        }
                    ],
                    handle,
                )

            candidates = KnowledgeCardSource(path).fetch(limit=10)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].metadata["stable_key"], "knowledge:money:test-card")
        self.assertEqual(candidates[0].score, 9.5)
        self.assertIn("出处：Test Book，Test Author，2026", candidates[0].summary)

    def test_rss_source_parses_atom_feed(self):
        xml = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>AI startup pricing shift</title>
            <link href="https://example.com/ai-news"/>
            <summary>AI startup changes pricing.</summary>
            <updated>2026-05-12T08:00:00Z</updated>
          </entry>
        </feed>"""

        with patch("urllib.request.urlopen", return_value=response_with(xml)):
            candidates = RSSSource("ai_news", ["https://example.com/feed"], "ai", "ai", ["company"]).fetch(
                date_from=date(2026, 5, 12),
                date_to=date(2026, 5, 13),
            )

        self.assertEqual(candidates[0].source, "ai_news")
        self.assertEqual(candidates[0].url, "https://example.com/ai-news")
        self.assertEqual(candidates[0].section_hint, "ai")

    def test_money_rss_source_adds_topic_tags(self):
        xml = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>Fed inflation data moves treasury yields</title>
            <link href="https://example.com/macro"/>
            <summary>Central bank rate expectations changed after CPI.</summary>
            <updated>2026-05-12T08:00:00Z</updated>
          </entry>
        </feed>"""

        with patch("urllib.request.urlopen", return_value=response_with(xml)):
            candidates = RSSSource("money_news", ["https://example.com/feed"], "money", "money", ["money-news"]).fetch(
                date_from=date(2026, 5, 12),
                date_to=date(2026, 5, 13),
            )

        self.assertEqual(candidates[0].section_hint, "money")
        self.assertIn("macro", candidates[0].topic_tags)

    def test_default_market_symbols_cover_broader_temperature_set(self):
        with patch.dict(os.environ, {}, clear=True):
            config = AppConfig.from_env_file("/tmp/definitely-missing-email-to-wechat.env")

        self.assertIn("spy.us", config.sources.market_symbols)
        self.assertIn("smh.us", config.sources.market_symbols)
        self.assertIn("uso.us", config.sources.market_symbols)
        self.assertIn("uup.us", config.sources.market_symbols)

    def test_multi_source_continues_after_source_failure(self):
        good = Mock()
        good.name = "good"
        good.fetch.return_value = []
        bad = Mock()
        bad.name = "bad"
        bad.fetch.side_effect = SourceFetchError("boom")

        candidates = MultiSourceFetcher([bad, good]).fetch(date(2026, 5, 12), date(2026, 5, 13))

        self.assertEqual(candidates, [])
        good.fetch.assert_called_once()

    def test_multi_source_default_includes_market_and_knowledge_sources(self):
        source_names = [source.name for source in MultiSourceFetcher(config=SourceConfig()).sources]

        self.assertIn("hackernews_ai", source_names)
        self.assertIn("money_market", source_names)
        self.assertIn("knowledge_cards", source_names)


if __name__ == "__main__":
    unittest.main()
