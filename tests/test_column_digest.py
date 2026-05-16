import json
import os
import tempfile
import unittest
from datetime import date, datetime
from dataclasses import replace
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
        self.assertEqual(ColumnDigestGenerator(config)._payload(sample_article(), [])["response_format"], {"type": "json_object"})
        self.assertEqual(digest.sections[0].items[0].source_links, ["https://example.com/ai"])
        self.assertEqual(digest.sections[2].commentary, "AI 在写代码，钱在找故事，人类在刷新余额。")

    def test_model_payload_separates_market_context_and_human_commentary_prompt(self):
        config = OpenAIConfig("https://api.example.com/v1", "", "model", False, "zh-CN")
        generator = ColumnDigestGenerator(config)
        payload = generator._payload(
            sample_article(),
            [
                {"title": "Market", "summary": "QQQ", "content_type": "market_snapshot", "bucket": "money"},
                {"title": "Knowledge", "summary": "Yield curve", "content_type": "knowledge", "bucket": "money"},
            ],
        )
        system_prompt = payload["messages"][0]["content"]
        user_payload = json.loads(payload["messages"][1]["content"])

        self.assertEqual(user_payload["market_context"][0]["title"], "Market")
        self.assertEqual(user_payload["knowledge_context"][0]["title"], "Knowledge")
        self.assertEqual(user_payload["news_candidates"], [])
        self.assertIn("first item must be a neutral market thermometer", system_prompt)
        self.assertIn("real person's daily note", system_prompt)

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

    def test_model_response_adds_carbon_commentary_when_missing(self):
        config = OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN")
        generated = {
            "title": "AI、金钱与碳基生物｜测试期",
            "issue": "测试期",
            "intro": "今天继续观察。",
            "sections": [
                {
                    "key": "ai",
                    "items": [
                        {
                            "title": "AI 工具更新",
                            "summary": "新的工具进入工作流。",
                            "significance": "AI 正在改变生产方式。",
                            "source_indexes": [0],
                        }
                    ],
                },
                {"key": "money", "items": []},
                {"key": "carbon", "items": []},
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

        self.assertIn("AI 工具更新", digest.sections[2].commentary)
        self.assertIn("AI 工具更新", ColumnDigestHTMLRenderer().render(digest))

    def test_model_market_snapshots_render_as_thermometer_list(self):
        config = OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN")
        candidates = [
            {
                "bucket": "money",
                "title": "QQQ 市场快照",
                "summary": "QQQ 最新价格约为 101。",
                "links": ["https://example.com/qqq"],
                "source": "money_market",
                "source_label": "市场数据",
                "content_type": "market_snapshot",
                "metadata": {"label": "纳指100ETF(QQQ)", "price": "101", "change_text": "相对开盘约变化 1.00%。"},
            },
            {
                "bucket": "money",
                "title": "BTC 加密市场快照",
                "summary": "BTC 最新美元价格约为 65000。",
                "links": ["https://example.com/btc"],
                "source": "coingecko",
                "source_label": "CoinGecko",
                "content_type": "market_snapshot",
                "metadata": {"label": "BITCOIN", "price": "65000", "change_text": "24 小时变化约为 1.23%。"},
            },
        ]
        generated = {
            "title": "AI、金钱与碳基生物｜测试期",
            "issue": "测试期",
            "intro": "今天继续观察。",
            "sections": [
                {"key": "ai", "items": []},
                {
                    "key": "money",
                    "items": [
                        {
                            "title": "市场温度计",
                            "summary": "主要资产走势分化。",
                            "significance": "只看数据，不推断原因。",
                            "source_indexes": [0, 1],
                        }
                    ],
                },
                {"key": "carbon", "commentary": "数据每天动，人类每天学着别乱动。"},
            ],
        }

        digest = ColumnDigestGenerator(config)._digest_from_json(
            sample_article(),
            candidates,
            json.dumps(generated, ensure_ascii=False),
        )
        html = ColumnDigestHTMLRenderer().render(digest)

        self.assertEqual(digest.sections[1].items[0].content_type, "market_snapshot")
        self.assertIn("01.</span> 市场温度计", html)
        self.assertIn("<table", html)
        self.assertIn("纳指100ETF(QQQ)", html)
        self.assertIn("BITCOIN", html)
        self.assertIn("相对开盘约变化 1.00%。", html)
        self.assertIn("24 小时变化约为 1.23%。", html)
        self.assertIn("核心指标", html)
        self.assertIn("仅作市场温度观察，不构成投资建议。", html)

    def test_market_thermometer_keeps_analysis_but_removes_boilerplate(self):
        digest = ColumnDigest(
            title="AI、金钱与碳基生物｜测试期",
            issue="测试期",
            date=None,
            intro="",
            sections=[
                ColumnSection("ai", "🤖 一、AI", "", []),
                ColumnSection(
                    "money",
                    "💰 二、金钱",
                    "",
                    [
                        ColumnItem(
                            "市场温度计",
                            "主要资产走势分化。",
                            (
                                "把这组数据当作温度计读就够了：科技、大盘、半导体与中概日内偏弱，"
                                "黄金接近平盘，美元小幅走高，原油相对更强。"
                                "它适合帮助读者校准当天的市场背景，不适合单独拿来解释世界。"
                            ),
                            [],
                            "市场数据 / CoinGecko",
                            content_type="market_snapshot",
                            metadata={
                                "market_items": [
                                    {
                                        "label": "纳指100ETF(QQQ)",
                                        "price": "101",
                                        "change_text": "相对开盘约变化 -1.00%。",
                                        "symbol_or_coin": "qqq.us",
                                    }
                                ]
                            },
                        )
                    ],
                ),
                ColumnSection("carbon", "🧬 三、碳基生物碎碎念", "", [], "人类继续围观。"),
            ],
            source="multi-source",
            original_message_id="m1",
        )

        html = ColumnDigestHTMLRenderer().render(digest)

        self.assertIn("今日读法", html)
        self.assertIn("科技、大盘、半导体与中概日内偏弱，黄金接近平盘，美元小幅走高，原油相对更强。", html)
        self.assertNotIn("把这组数据当作温度计读就够了", html)
        self.assertNotIn("不适合单独拿来解释世界", html)
        self.assertEqual(html.count("仅作市场温度观察，不构成投资建议。"), 1)

    def test_money_section_with_only_market_model_items_gets_followup(self):
        config = OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN")
        candidates = [
            {
                "bucket": "money",
                "title": "QQQ 市场快照",
                "summary": "QQQ 最新价格约为 101。",
                "links": ["https://example.com/qqq"],
                "source": "money_market",
                "source_label": "市场数据",
                "content_type": "market_snapshot",
                "metadata": {"label": "纳指100ETF(QQQ)", "price": "101", "change_text": "相对开盘约变化 1.00%。"},
            },
            {
                "bucket": "money",
                "title": "SPY 市场快照",
                "summary": "SPY 最新价格约为 500。",
                "links": ["https://example.com/spy"],
                "source": "money_market",
                "source_label": "市场数据",
                "content_type": "market_snapshot",
                "metadata": {"label": "标普500ETF(SPY)", "price": "500", "change_text": "相对开盘约变化 -0.20%。"},
            },
            {
                "bucket": "money",
                "title": "什么是收益率曲线？",
                "summary": "收益率曲线描述不同期限国债利率。",
                "links": [],
                "source": "knowledge_cards",
                "source_label": "知识卡",
                "content_type": "knowledge",
            },
        ]
        generated = {
            "title": "AI、金钱与碳基生物｜测试期",
            "issue": "测试期",
            "intro": "今天继续观察。",
            "sections": [
                {"key": "ai", "items": []},
                {
                    "key": "money",
                    "items": [
                        {"title": "市场温度计 A", "summary": "市场 A。", "significance": "", "source_indexes": [0]},
                        {"title": "市场温度计 B", "summary": "市场 B。", "significance": "", "source_indexes": [1]},
                    ],
                },
                {"key": "carbon", "commentary": "数据每天动，人类每天学。"},
            ],
        }

        digest = ColumnDigestGenerator(config)._digest_from_json(
            sample_article(),
            candidates,
            json.dumps(generated, ensure_ascii=False),
        )
        html = ColumnDigestHTMLRenderer().render(digest)

        self.assertEqual([item.content_type for item in digest.sections[1].items], ["market_snapshot", "market_snapshot", "knowledge"])
        self.assertEqual(html.count("市场温度计"), 1)
        self.assertIn("纳指100ETF(QQQ)", html)
        self.assertIn("标普500ETF(SPY)", html)
        self.assertIn("02.</span> 什么是收益率曲线？", html)

    def test_renderer_contains_brand_sections(self):
        digest = ColumnDigest(
            title="AI、金钱与碳基生物｜测试期",
            issue="测试期",
            date=None,
            intro="今天继续观察。",
            sections=[
                ColumnSection("ai", "🤖 一、AI", "", [ColumnItem("标题", "摘要", "意义", ["https://example.com"], "Hacker News")]),
                ColumnSection("money", "💰 二、金钱", "", []),
                ColumnSection("carbon", "🧬 三、碳基生物碎碎念", "", [], "评论"),
            ],
            source="tldr",
            original_message_id="m1",
        )

        html = ColumnDigestHTMLRenderer().render(digest)

        self.assertIn("🤖 一、AI", html)
        self.assertIn("💰 二、金钱", html)
        self.assertIn("🧬 三、碳基生物碎碎念", html)
        self.assertNotIn("硅基的狂欢", html)
        self.assertNotIn("印钞机与游乐场", html)
        self.assertNotIn("我的碎碎念", html)
        self.assertNotIn("为什么重要：", html)
        self.assertIn("意义", html)
        self.assertIn("来源：Hacker News", html)
        self.assertIn("来源1", html)
        self.assertIn('href="https://example.com"', html)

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
        self.assertIn("来源1", html)

    def test_fallback_money_section_puts_market_snapshot_first(self):
        config = OpenAIConfig("https://api.example.com/v1", "", "model", False, "zh-CN")
        digest = ColumnDigestGenerator(config).generate_from_sources(
            [
                SourceCandidate(
                    "money_news",
                    "AI startup raises funding",
                    "Startup financing news.",
                    "https://example.com/funding",
                    datetime(2026, 5, 17),
                    80,
                    "money",
                    section_hint="money",
                ),
                SourceCandidate(
                    "money_market",
                    "NASDAQ snapshot",
                    "QQQ latest close.",
                    "https://example.com/qqq",
                    datetime(2026, 5, 17),
                    30,
                    "money",
                    metadata={"label": "纳指100ETF(QQQ)", "price": "101", "change_text": "相对开盘约变化 1.00%。"},
                    section_hint="money",
                    content_type="market_snapshot",
                ),
            ],
            issue="2026-05-18",
            date_from=date(2026, 5, 15),
            date_to=date(2026, 5, 18),
        )

        self.assertEqual(digest.sections[1].items[0].title, "NASDAQ snapshot")
        html = ColumnDigestHTMLRenderer().render(digest)
        self.assertIn("市场温度计", html)
        self.assertIn("纳指100ETF(QQQ)", html)
        self.assertIn("02.</span> AI startup raises funding", html)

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

    def test_pipeline_run_column_refuses_fallback_draft_by_default(self):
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

        self.assertEqual(first[0].status, "skipped")
        self.assertEqual(first[0].detail, "fallback draft refused")
        self.assertEqual(len(publisher.published), 0)

    def test_pipeline_run_column_can_publish_model_issue_and_save_artifacts(self):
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

        generated = {
            "title": "AI、金钱与碳基生物｜测试期",
            "issue": "2026-05-18",
            "intro": "今天继续观察。",
            "sections": [
                {
                    "key": "ai",
                    "items": [
                        {
                            "title": "模型发布",
                            "summary": "OpenAI 发布模型。",
                            "significance": "模型能力仍是生态核心变量。",
                            "source_indexes": [0],
                        }
                    ],
                },
                {"key": "money", "items": []},
                {"key": "carbon", "commentary": "工具继续变强，人类继续判断哪些变化真的有用。"},
            ],
        }
        response = Mock()
        response.status = 200
        response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": json.dumps(generated, ensure_ascii=False)}}]}
        ).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with tempfile.TemporaryDirectory() as temp_dir:
            config = replace(
                test_config(temp_dir + "/state.sqlite"),
                openai=OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN"),
            )
            publisher = FakePublisher()
            state = StateStore(config.state_db)
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox([]),
                state=state,
                publisher=publisher,
                source_fetcher=FakeSourceFetcher(),
            )

            with patch("urllib.request.urlopen", return_value=response):
                first = pipeline.run_column(
                    dry_run=False,
                    issue="2026-05-18",
                    date_from=date(2026, 5, 15),
                    date_to=date(2026, 5, 18),
                    include_tldr=False,
                    save_run=True,
                    runs_dir=temp_dir + "/runs",
                )
            second = pipeline.run_column(
                dry_run=False,
                issue="2026-05-18",
                date_from=date(2026, 5, 15),
                date_to=date(2026, 5, 18),
                include_tldr=False,
            )
            used_url_recorded = state.is_used_url("https://example.com/ai")
            run_dir = temp_dir + "/runs/2026-05-18"
            artifact_files_exist = [
                os.path.exists(run_dir + "/raw_candidates.json"),
                os.path.exists(run_dir + "/selected_candidates.json"),
                os.path.exists(run_dir + "/market_snapshot.json"),
                os.path.exists(run_dir + "/knowledge_cards.json"),
                os.path.exists(run_dir + "/dedupe_report.json"),
                os.path.exists(run_dir + "/model_request.json"),
                os.path.exists(run_dir + "/model_response_raw.txt"),
                os.path.exists(run_dir + "/model_response.json"),
                os.path.exists(run_dir + "/digest.json"),
                os.path.exists(run_dir + "/preview.html"),
                os.path.exists(run_dir + "/publish_report.json"),
                os.path.exists(run_dir + "/publish_report.txt"),
                os.path.exists(run_dir + "/publish_result.json"),
            ]
            with open(run_dir + "/model_request.json", encoding="utf-8") as handle:
                model_request_text = handle.read()
            with open(run_dir + "/publish_report.json", encoding="utf-8") as handle:
                publish_report = json.load(handle)
            with open(run_dir + "/publish_result.json", encoding="utf-8") as handle:
                publish_result = json.load(handle)

        self.assertEqual(first[0].status, "created")
        self.assertEqual(second[0].status, "skipped")
        self.assertEqual(len(publisher.published), 1)
        self.assertTrue(used_url_recorded)
        self.assertEqual(artifact_files_exist, [True, True, True, True, True, True, True, True, True, True, True, True, True])
        self.assertNotIn("Bearer", model_request_text)
        self.assertTrue(publish_report["can_create_draft"])
        self.assertEqual(publish_report["generated_by"], "model")
        self.assertEqual(publish_report["selected_by_source"], {"hackernews": 1})
        self.assertEqual(publish_result["media_id"], "draft-media-id")
        self.assertIn("artifacts=", first[0].detail)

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
                save_run=True,
                runs_dir=temp_dir + "/runs",
            )

        self.assertEqual(results[0].status, "dry-run")
        self.assertIn("generated_by=fallback", results[0].detail)
        self.assertIn("artifacts=", results[0].detail)
        self.assertIn("preview=", results[0].detail)
        self.assertIn("report=", results[0].detail)

    def test_pipeline_run_column_saves_bad_model_response_for_review(self):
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

        response = Mock()
        response.status = 200
        response.read.return_value = json.dumps({"choices": [{"message": {"content": '{"title":"bad"'}}]}).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with tempfile.TemporaryDirectory() as temp_dir:
            config = replace(
                test_config(temp_dir + "/state.sqlite"),
                openai=OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN"),
            )
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox([]),
                state=StateStore(config.state_db),
                publisher=FakePublisher(),
                source_fetcher=FakeSourceFetcher(),
            )

            with patch("urllib.request.urlopen", return_value=response):
                results = pipeline.run_column(
                    dry_run=True,
                    issue="2026-05-18",
                    date_from=date(2026, 5, 15),
                    date_to=date(2026, 5, 18),
                    include_tldr=False,
                    save_run=True,
                    runs_dir=temp_dir + "/runs",
                )
            run_dir = temp_dir + "/runs/2026-05-18"
            raw_exists = os.path.exists(run_dir + "/model_response_raw.txt")
            parsed_exists = os.path.exists(run_dir + "/model_response.json")
            report_exists = os.path.exists(run_dir + "/publish_report.txt")
            with open(run_dir + "/model_response_raw.txt", encoding="utf-8") as handle:
                raw_text = handle.read()
            with open(run_dir + "/publish_report.json", encoding="utf-8") as handle:
                publish_report = json.load(handle)

        self.assertEqual(results[0].status, "dry-run")
        self.assertIn("generated_by=fallback", results[0].detail)
        self.assertTrue(raw_exists)
        self.assertFalse(parsed_exists)
        self.assertTrue(report_exists)
        self.assertIn('{"title":"bad"', raw_text)
        self.assertFalse(publish_report["can_create_draft"])
        self.assertIn("model generation fell back", publish_report["blocking_reasons"][0])


if __name__ == "__main__":
    unittest.main()
