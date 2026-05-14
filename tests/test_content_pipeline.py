import json
import unittest
from unittest.mock import Mock, patch

from email_to_wechat.config import OpenAIConfig
from email_to_wechat.html_utils import html_to_text
from email_to_wechat.models import Article, ArticleItem, ArticleSection, MailMessage
from email_to_wechat.parser import TldrParser
from email_to_wechat.renderer import WeChatHTMLRenderer
from email_to_wechat.translator import OpenAICompatibleTranslator


class ContentPipelineTests(unittest.TestCase):
    def test_html_to_text_keeps_links(self):
        text = html_to_text("<p>Hello <a href='https://example.com'>link</a></p>")

        self.assertIn("Hello", text)
        self.assertIn("https://example.com", text)

    def test_tldr_parser_removes_unsubscribe_and_splits_sections(self):
        message = MailMessage(
            uid="1",
            message_id="m1",
            sender="hello@tldrnewsletter.com",
            subject="TLDR: Web Dev",
            date=None,
            text=(
                "Big Tech & Startups\n\n"
                "First item https://example.com\n\n"
                "unsubscribe from this newsletter\n\n"
                "Programming, Design & Data Science\n\n"
                "- Python item\n"
            ),
        )

        article = TldrParser().parse(message)

        self.assertEqual(article.title, "Web Dev")
        self.assertEqual(len(article.sections), 2)
        self.assertNotIn("unsubscribe", article.sections[0].body.lower())
        self.assertEqual(article.sections[0].items[0].links, ["https://example.com"])
        self.assertNotIn("https://example.com", article.sections[0].items[0].summary)

    def test_renderer_outputs_wechat_html(self):
        article = Article(
            title="Title",
            source="tldr",
            date=None,
            digest="Digest",
            sections=[
                ArticleSection(
                    "Section",
                    "Body https://example.com",
                    items=[ArticleItem("Item", "Body https://example.com", ["https://example.com"])],
                )
            ],
            original_message_id="m1",
        )

        html = WeChatHTMLRenderer().render(article)

        self.assertIn("来源1", html)
        self.assertIn('href="https://example.com"', html)
        self.assertNotIn(">https://example.com<", html)

    def test_translator_accepts_openai_compatible_response(self):
        config = OpenAIConfig(
            base_url="https://api.example.com/v1",
            api_key="key",
            model="model",
            translation_enabled=True,
            target_language="zh-CN",
        )
        translated = {
            "title": "标题",
            "digest": "摘要",
            "sections": [{"title": "段落", "body": "正文", "items": [{"title": "条目", "summary": "内容"}]}],
        }
        response = Mock()
        fenced_json = "```json\n%s\n```" % json.dumps(translated, ensure_ascii=False)
        response.read.return_value = json.dumps({"choices": [{"message": {"content": fenced_json}}]}).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with patch("urllib.request.urlopen", return_value=response):
            article = Article(
                "Title",
                "tldr",
                None,
                "Digest",
                [ArticleSection("S", "Body", items=[ArticleItem("Item", "Body", ["https://example.com"])])],
                "m1",
            )
            result = OpenAICompatibleTranslator(config).translate(article)

        self.assertEqual(result.title, "标题")
        self.assertEqual(result.sections[0].body, "正文")
        self.assertEqual(result.sections[0].items[0].title, "条目")
        self.assertEqual(result.sections[0].items[0].links, ["https://example.com"])

    def test_translator_payload_omits_raw_section_body(self):
        config = OpenAIConfig(
            base_url="https://api.example.com/v1",
            api_key="key",
            model="model",
            translation_enabled=True,
            target_language="zh-CN",
        )
        article = Article(
            "Title",
            "tldr",
            None,
            "Digest",
            [ArticleSection("S", "Very long raw body", items=[ArticleItem("Item", "Summary", [])])],
            "m1",
        )

        payload = OpenAICompatibleTranslator(config)._payload(article)
        user_content = json.loads(payload["messages"][1]["content"])

        self.assertEqual(user_content["sections"][0]["body"], "")
        self.assertEqual(user_content["sections"][0]["items"][0]["summary"], "Summary")


if __name__ == "__main__":
    unittest.main()
