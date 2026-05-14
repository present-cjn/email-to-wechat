import json
import unittest
from unittest.mock import Mock, patch

from email_to_wechat.config import OpenAIConfig
from email_to_wechat.html_utils import html_to_text
from email_to_wechat.models import Article, ArticleSection, MailMessage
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

    def test_renderer_outputs_wechat_html(self):
        article = Article(
            title="Title",
            source="tldr",
            date=None,
            digest="Digest",
            sections=[ArticleSection("Section", "Body https://example.com")],
            original_message_id="m1",
        )

        html = WeChatHTMLRenderer().render(article)

        self.assertIn("<h1", html)
        self.assertIn("https://example.com", html)

    def test_translator_accepts_openai_compatible_response(self):
        config = OpenAIConfig(
            base_url="https://api.example.com/v1",
            api_key="key",
            model="model",
            translation_enabled=True,
            target_language="zh-CN",
        )
        translated = {"title": "标题", "digest": "摘要", "sections": [{"title": "段落", "body": "正文"}]}
        response = Mock()
        response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": json.dumps(translated, ensure_ascii=False)}}]}
        ).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with patch("urllib.request.urlopen", return_value=response):
            article = Article("Title", "tldr", None, "Digest", [ArticleSection("S", "Body")], "m1")
            result = OpenAICompatibleTranslator(config).translate(article)

        self.assertEqual(result.title, "标题")
        self.assertEqual(result.sections[0].body, "正文")


if __name__ == "__main__":
    unittest.main()
