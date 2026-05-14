import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from email_to_wechat.briefing import BriefingGenerator, BriefingHTMLRenderer
from email_to_wechat.config import OpenAIConfig
from email_to_wechat.models import Article, ArticleItem, ArticleSection, Briefing, BriefingItem, MailMessage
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
                    ArticleItem("OpenAI ships a model", "The model improves coding tasks.", ["https://example.com/ai"]),
                    ArticleItem("Join our webinar", "Register for a sponsored webinar.", ["https://example.com/ad"]),
                ],
            ),
            ArticleSection(
                "Security",
                "",
                items=[
                    ArticleItem("Critical package bug", "A supply-chain bug affects developers.", ["https://example.com/sec"])
                ],
            ),
        ],
        original_message_id="m1",
    )


class BriefingTests(unittest.TestCase):
    def test_candidate_filter_removes_marketing_noise(self):
        config = OpenAIConfig("https://api.example.com/v1", "", "model", False, "zh-CN")
        generator = BriefingGenerator(config)

        candidates = generator._candidate_items(sample_article())

        self.assertEqual(len(candidates), 2)
        self.assertNotIn("webinar", " ".join(candidate["title"].lower() for candidate in candidates))

    def test_model_response_creates_briefing_and_keeps_links(self):
        config = OpenAIConfig("https://api.example.com/v1", "key", "model", True, "zh-CN")
        generated = {
            "title": "每日科技前沿",
            "overview": "今天的重点是 AI 与安全。",
            "items": [
                {
                    "title": "OpenAI 推出模型更新",
                    "summary": "新模型改善了编码任务表现。",
                    "significance": "开发者工具链可能继续被 AI 重塑。",
                    "category": "AI",
                    "source_indexes": [0],
                }
            ],
        }
        response = Mock()
        response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": "```json\n%s\n```" % json.dumps(generated, ensure_ascii=False)}}]}
        ).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with patch("urllib.request.urlopen", return_value=response):
            briefing = BriefingGenerator(config).generate(sample_article())

        self.assertEqual(briefing.title, "每日科技前沿")
        self.assertEqual(briefing.items[0].source_links, ["https://example.com/ai"])

    def test_renderer_outputs_self_contained_briefing_html(self):
        briefing = Briefing(
            title="每日科技前沿",
            date=None,
            overview="今天关注 AI。",
            items=[
                BriefingItem(
                    "OpenAI 模型更新",
                    "新模型改善了编码任务表现。",
                    "值得关注开发者工具变化。",
                    "AI",
                    ["https://example.com/ai"],
                )
            ],
            source="tldr",
            original_message_id="m1",
        )

        html = BriefingHTMLRenderer().render(briefing)

        self.assertIn("每日科技前沿", html)
        self.assertIn("看点", html)
        self.assertIn('href="https://example.com/ai"', html)

    def test_pipeline_briefing_mode_publishes_briefing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            publisher = FakePublisher()
            message = MailMessage(
                "1",
                "m1",
                "hello@tldrnewsletter.com",
                "TLDR: Test",
                None,
                "AI\n\nOpenAI ships a model https://example.com/ai",
            )
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox([message]),
                state=StateStore(config.state_db),
                publisher=publisher,
            )

            results = pipeline.run(dry_run=False, limit=1, max_drafts=1, mode="briefing")

        self.assertEqual(results[0].status, "created")
        self.assertEqual(len(publisher.published), 1)
        self.assertIn("每日科技前沿", publisher.published[0][0].title)


if __name__ == "__main__":
    unittest.main()
