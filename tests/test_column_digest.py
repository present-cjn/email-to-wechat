import json
import tempfile
import unittest
from datetime import date, datetime
from unittest.mock import Mock, patch

from email_to_wechat.column_digest import ColumnDigestGenerator, ColumnDigestHTMLRenderer
from email_to_wechat.config import OpenAIConfig
from email_to_wechat.models import Article, ArticleItem, ArticleSection, ColumnDigest, ColumnItem, ColumnSection, MailMessage, SourceCandidate
from email_to_wechat.pipeline import Pipeline
from email_to_wechat.state import StateStore
from tests.test_wechat_pipeline import FakeMailbox, FakePublisher, test_config


def sample_article():
    return Article(
        title="TLDR Sample",
        source="tldr",
        date=None,
        digest="Digest",
        sections=[
            ArticleSection(
                "AI",
                "",
                items=[
                    ArticleItem("OpenAI agent update", "New AI agents improve coding work.", ["https://example.com/ai"]),
                    ArticleItem("Sponsored webinar", "Register for a sponsored webinar.", ["https://example.com/ad"]),
                ],
            ),
            ArticleSection(
                "Crypto",
                "",
                items=[
                    ArticleItem("Ethereum market signal", "ETH liquidity changes after an upgrade.", ["https://example.com/eth"])
                ],
            ),
        ],
        original_message_id="m1",
    )


class ColumnDigestTests(unittest.TestCase):
    def test_candidate_classification_filters_noise(self):
        config = OpenAIConfig("https://api.example.com/v1", "", "model", False, "zh-CN")
        candidates = ColumnDigestGenerator(config)._candidate_items(sample_article())

        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0]["bucket"], "ai")
        self.assertEqual(candidates[1]["bucket"], "money")

    def test_model_response_creates_three_sections_and_keeps_links(self):
        config = OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN")
        generated = {
            "title": "AI、金钱与碳基生物｜测试期",
            "issue": "测试期",
            "intro": "今天 AI 和钱继续互相奔赴。",
            "sections": [
                {
                    "key": "ai",
                    "items": [
                        {
                            "title": "AI Agent 更新",
                            "summary": "新的 Agent 能改善编码工作流。",
                            "significance": "开发者工具会继续被 AI 重塑。",
                            "source_indexes": [0],
                        }
                    ],
                },
                {
                    "key": "money",
                    "items": [
                        {
                            "title": "ETH 流动性变化",
                            "summary": "升级后市场流动性出现变化。",
                            "significance": "Web3 叙事仍和市场资金强相关。",
                            "source_indexes": [1],
                        }
                    ],
                },
                {"key": "carbon", "commentary": "AI 在写代码，钱在找故事，人类在刷新余额。"},
            ],
        }
        response = Mock()
        response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": json.dumps(generated, ensure_ascii=False)}}]}
        ).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with patch("urllib.request.urlopen", return_value=response):
            digest = ColumnDigestGenerator(config).generate(sample_article())

        self.assertEqual(len(digest.sections), 3)
        self.assertEqual(digest.sections[0].items[0].source_links, ["https://example.com/ai"])
        self.assertEqual(digest.sections[2].commentary, "AI 在写代码，钱在找故事，人类在刷新余额。")

    def test_model_response_ignores_non_dict_sections(self):
        config = OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN")
        generated = {
            "title": "AI、金钱与碳基生物｜测试期",
            "issue": "测试期",
            "intro": "今天继续观察。",
            "sections": [
                "bad section",
                {
                    "key": "ai",
                    "items": [
                        {
                            "title": "AI Agent 更新",
                            "summary": "新的 Agent 能改善编码工作流。",
                            "significance": "开发者工具会继续变化。",
                            "source_indexes": [0],
                        }
                    ],
                },
                {"key": "carbon", "commentary": "评论"},
            ],
        }
        response = Mock()
        response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": json.dumps(generated, ensure_ascii=False)}}]}
        ).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with patch("urllib.request.urlopen", return_value=response):
            digest = ColumnDigestGenerator(config).generate(sample_article())

        self.assertEqual(digest.sections[0].items[0].title, "AI Agent 更新")

    def test_renderer_contains_brand_sections(self):
        digest = ColumnDigest(
            title="AI、金钱与碳基生物｜测试期",
            issue="测试期",
            date=None,
            intro="今天继续观察。",
            sections=[
                ColumnSection("ai", "🤖 一、AI", "硅基的狂欢", [ColumnItem("标题", "摘要", "意义", ["https://example.com"], "Hacker News")]),
                ColumnSection("money", "💰 二、金钱", "印钞机与游乐场", []),
                ColumnSection("carbon", "🧬 三、碳基生物观察", "我的碎碎念", [], "评论"),
            ],
            source="tldr",
            original_message_id="m1",
        )

        html = ColumnDigestHTMLRenderer().render(digest)

        self.assertIn("🤖 一、AI", html)
        self.assertIn("💰 二、金钱", html)
        self.assertIn("🧬 三、碳基生物观察", html)
        self.assertIn("来源：Hacker News", html)
        self.assertNotIn("来源1", html)
        self.assertNotIn("href=", html)

    def test_fallback_uses_multi_source_draft_copy(self):
        config = OpenAIConfig("https://api.example.com/v1", "", "model", False, "zh-CN")
        digest = ColumnDigestGenerator(config).generate_from_sources(
            [
                SourceCandidate(
                    "hackernews",
                    "Claude for Small Business",
                    "Hacker News 热门讨论。",
                    "https://example.com/claude",
                    datetime(2026, 5, 17),
                    120,
                    "money",
                )
            ],
            issue="2026-05-18",
            date_from=date(2026, 5, 15),
            date_to=date(2026, 5, 18),
        )
        html = ColumnDigestHTMLRenderer().render(digest)

        self.assertIn("模型生成未成功", digest.intro)
        self.assertNotIn("TLDR 候选条目", html)
        self.assertIn("来源：Hacker News", html)
        self.assertNotIn("来源1", html)

    def test_generate_from_sources_uses_issue_and_source_links(self):
        config = OpenAIConfig("https://api.example.com/v1", "", "model", False, "zh-CN")
        digest = ColumnDigestGenerator(config).generate_from_sources(
            [
                SourceCandidate(
                    "hackernews",
                    "OpenAI ships agent runtime",
                    "AI agents get easier to deploy.",
                    "https://example.com/ai",
                    datetime(2026, 5, 18),
                    100,
                    "ai",
                ),
                SourceCandidate(
                    "github",
                    "Bitcoin wallet startup raises funding",
                    "Crypto infrastructure funding returns.",
                    "https://example.com/money",
                    datetime(2026, 5, 18),
                    50,
                    "money",
                ),
            ],
            issue="2026-05-18",
            date_from=date(2026, 5, 15),
            date_to=date(2026, 5, 18),
        )

        self.assertEqual(digest.issue, "2026-05-18")
        self.assertEqual(digest.source, "multi-source")
        self.assertEqual(digest.sections[0].items[0].source_links, ["https://example.com/ai"])
        self.assertEqual(digest.sections[0].items[0].source_label, "Hacker News")

    def test_model_invalid_json_falls_back_and_logs_response_excerpt(self):
        config = OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN")
        response = Mock()
        response.status = 200
        response.read.return_value = json.dumps({"choices": [{"message": {"content": "not json"}}]}).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with patch("urllib.request.urlopen", return_value=response):
            with self.assertLogs("email_to_wechat.column_digest", level="WARNING") as logs:
                digest = ColumnDigestGenerator(config).generate(sample_article())

        self.assertEqual(digest.metadata["generated_by"], "fallback")
        self.assertIn("model content was not JSON", "\n".join(logs.output))

    def test_pipeline_column_mode_publishes_column_digest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            publisher = FakePublisher()
            message = MailMessage(
                "1",
                "m1",
                "hello@tldrnewsletter.com",
                "TLDR: Test",
                None,
                "AI\n\nOpenAI agent update https://example.com/ai\n\nCrypto\n\nEthereum market signal https://example.com/eth",
            )
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox([message]),
                state=StateStore(config.state_db),
                publisher=publisher,
            )

            results = pipeline.run(dry_run=False, limit=1, max_drafts=1, mode="column")

        self.assertEqual(results[0].status, "created")
        self.assertIn("AI、金钱与碳基生物", publisher.published[0][0].title)

    def test_pipeline_run_column_publishes_single_multi_source_issue(self):
        class FakeSourceFetcher:
            def fetch(self, date_from, date_to, limit_per_source):
                return [
                    SourceCandidate(
                        "hackernews",
                        "OpenAI model launch",
                        "AI model improves coding.",
                        "https://example.com/ai",
                        datetime(2026, 5, 17),
                        100,
                    )
                ]

        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            publisher = FakePublisher()
            state = StateStore(config.state_db)
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox([]),
                state=state,
                publisher=publisher,
                source_fetcher=FakeSourceFetcher(),
            )

            first = pipeline.run_column(
                dry_run=False,
                issue="2026-05-18",
                date_from=date(2026, 5, 15),
                date_to=date(2026, 5, 18),
                include_tldr=False,
            )
            second = pipeline.run_column(
                dry_run=False,
                issue="2026-05-18",
                date_from=date(2026, 5, 15),
                date_to=date(2026, 5, 18),
                include_tldr=False,
            )
            used_url_recorded = state.is_used_url("https://example.com/ai")

        self.assertEqual(first[0].status, "created")
        self.assertEqual(second[0].status, "skipped")
        self.assertEqual(len(publisher.published), 1)
        self.assertTrue(used_url_recorded)

    def test_pipeline_run_column_dry_run_reports_generation_path(self):
        class FakeSourceFetcher:
            def fetch(self, date_from, date_to, limit_per_source):
                return [
                    SourceCandidate(
                        "hackernews",
                        "OpenAI model launch",
                        "AI model improves coding.",
                        "https://example.com/ai",
                        datetime(2026, 5, 17),
                        100,
                    )
                ]

        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox([]),
                state=StateStore(config.state_db),
                publisher=FakePublisher(),
                source_fetcher=FakeSourceFetcher(),
            )

            results = pipeline.run_column(
                dry_run=True,
                issue="2026-05-18",
                date_from=date(2026, 5, 15),
                date_to=date(2026, 5, 18),
                include_tldr=False,
            )

        self.assertEqual(results[0].status, "dry-run")
        self.assertIn("generated_by=fallback", results[0].detail)


if __name__ == "__main__":
    unittest.main()
