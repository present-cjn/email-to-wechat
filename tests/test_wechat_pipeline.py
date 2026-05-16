import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from email_to_wechat.config import AppConfig, ImapConfig, MailRuleConfig, OpenAIConfig, WeChatConfig
from email_to_wechat.models import MailMessage
from email_to_wechat.pipeline import Pipeline
from email_to_wechat.state import StateStore
from email_to_wechat.wechat import WeChatDraftPublisher, WeChatError


def test_config(state_db):
    return AppConfig(
        log_level="INFO",
        state_db=state_db,
        imap=ImapConfig("imap.example.com", 993, "user", "pass", timeout_seconds=15),
        mail_rule=MailRuleConfig(from_contains="tldr", subject_contains="tldr"),
        openai=OpenAIConfig("https://api.example.com/v1", "", "model", False, "zh-CN"),
        wechat=WeChatConfig("appid", "secret", "author", "cover"),
    )


class FakeMailbox:
    def __init__(self, messages):
        self.messages = messages
        self.calls = []

    def fetch_recent(self, limit=10, include_seen=False, date_from=None, date_to=None):
        self.calls.append(
            {
                "limit": limit,
                "include_seen": include_seen,
                "date_from": date_from,
                "date_to": date_to,
            }
        )
        return self.messages[:limit]


class FakePublisher:
    def __init__(self):
        self.published = []

    def publish(self, article, html):
        self.published.append((article, html))
        return Mock(media_id="draft-media-id")


class WeChatPublisherTests(unittest.TestCase):
    def test_publish_creates_draft(self):
        config = WeChatConfig("appid", "secret", "author", "cover")
        publisher = WeChatDraftPublisher(config)
        responses = [
            {"access_token": "token", "expires_in": 7200},
            {"media_id": "draft-id"},
        ]

        def fake_urlopen(request, timeout=30):
            response = Mock()
            response.read.return_value = json.dumps(responses.pop(0)).encode("utf-8")
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = publisher.publish(
                Mock(title="Title", digest="Digest"),
                "<p>content</p>",
            )

        self.assertEqual(result.media_id, "draft-id")

    def test_build_payload_validates_and_truncates_publish_fields(self):
        config = WeChatConfig("appid", "secret", "author", "cover")
        publisher = WeChatDraftPublisher(config)
        article = Mock(title="T" * 80, digest="D" * 150)

        payload = publisher.build_payload(article, "  <p>content</p>  ")
        article_payload = payload["articles"][0]

        self.assertEqual(len(article_payload["title"]), 64)
        self.assertEqual(len(article_payload["digest"]), 120)
        self.assertEqual(article_payload["content"], "<p>content</p>")
        self.assertEqual(article_payload["thumb_media_id"], "cover")

    def test_build_payload_rejects_empty_content_and_missing_cover(self):
        publisher = WeChatDraftPublisher(WeChatConfig("appid", "secret", "author", ""))

        with self.assertRaisesRegex(WeChatError, "WECHAT_COVER_MEDIA_ID"):
            publisher.build_payload(Mock(title="Title", digest="Digest"), "<p>content</p>")

        publisher = WeChatDraftPublisher(WeChatConfig("appid", "secret", "author", "cover"))
        with self.assertRaisesRegex(WeChatError, "content is empty"):
            publisher.build_payload(Mock(title="Title", digest="Digest"), " ")

    def test_check_connection_validates_token_and_cover_media(self):
        config = WeChatConfig("appid", "secret", "author", "cover")
        publisher = WeChatDraftPublisher(config)
        responses = [
            json.dumps({"access_token": "token", "expires_in": 7200}).encode("utf-8"),
            b"\x89PNG image bytes",
        ]
        requested_urls = []

        def fake_urlopen(request, timeout=30):
            requested_urls.append(request.full_url)
            response = Mock()
            response.read.return_value = responses.pop(0)
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = publisher.check_connection(validate_cover=True)

        self.assertTrue(result.access_token_ok)
        self.assertTrue(result.cover_media_ok)
        self.assertIn("/token?", requested_urls[0])
        self.assertIn("/material/get_material?", requested_urls[1])

    def test_check_connection_can_skip_cover_media_validation(self):
        config = WeChatConfig("appid", "secret", "author", "")
        publisher = WeChatDraftPublisher(config)
        response = Mock()
        response.read.return_value = json.dumps({"access_token": "token", "expires_in": 7200}).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)

        with patch("urllib.request.urlopen", return_value=response):
            result = publisher.check_connection(validate_cover=False)

        self.assertTrue(result.access_token_ok)
        self.assertFalse(result.cover_media_ok)

    def test_check_connection_reports_cover_media_error(self):
        config = WeChatConfig("appid", "secret", "author", "bad-cover")
        publisher = WeChatDraftPublisher(config)
        responses = [
            json.dumps({"access_token": "token", "expires_in": 7200}).encode("utf-8"),
            json.dumps({"errcode": 40007, "errmsg": "invalid media_id"}).encode("utf-8"),
        ]

        def fake_urlopen(request, timeout=30):
            response = Mock()
            response.read.return_value = responses.pop(0)
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaisesRegex(WeChatError, "cover media error 40007"):
                publisher.check_connection(validate_cover=True)


class PipelineTests(unittest.TestCase):
    def test_dry_run_does_not_publish(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            publisher = FakePublisher()
            message = MailMessage("1", "m1", "hello@tldrnewsletter.com", "TLDR: Test", None, "Body")
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox([message]),
                state=StateStore(config.state_db),
                publisher=publisher,
            )

            results = pipeline.run(dry_run=True, limit=1)

        self.assertEqual(results[0].status, "dry-run")
        self.assertEqual(publisher.published, [])

    def test_publish_marks_processed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            publisher = FakePublisher()
            message = MailMessage("1", "m1", "hello@tldrnewsletter.com", "TLDR: Test", None, "Body")
            state = StateStore(config.state_db)
            pipeline = Pipeline(config, mailbox=FakeMailbox([message]), state=state, publisher=publisher)

            first = pipeline.run(dry_run=False, limit=1)
            second = pipeline.run(dry_run=False, limit=1)

        self.assertEqual(first[0].status, "created")
        self.assertEqual(second[0].status, "skipped")
        self.assertEqual(len(publisher.published), 1)

    def test_dry_run_ignore_state_reprocesses_processed_message_without_publishing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            publisher = FakePublisher()
            message = MailMessage("1", "m1", "hello@tldrnewsletter.com", "TLDR: Test", None, "Body")
            state = StateStore(config.state_db)
            state.mark_processed("m1", "TLDR: Test", status="published", draft_media_id="old")
            pipeline = Pipeline(config, mailbox=FakeMailbox([message]), state=state, publisher=publisher)

            results = pipeline.run(dry_run=True, limit=1, ignore_state=True)

        self.assertEqual(results[0].status, "dry-run")
        self.assertEqual(publisher.published, [])

    def test_real_run_can_reprocess_processed_message_when_explicit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            publisher = FakePublisher()
            message = MailMessage("1", "m1", "hello@tldrnewsletter.com", "TLDR: Test", None, "Body")
            state = StateStore(config.state_db)
            state.mark_processed("m1", "TLDR: Test", status="published", draft_media_id="old")
            pipeline = Pipeline(config, mailbox=FakeMailbox([message]), state=state, publisher=publisher)

            results = pipeline.run(dry_run=False, limit=1, max_drafts=1, ignore_state=True)

        self.assertEqual(results[0].status, "created")
        self.assertEqual(len(publisher.published), 1)

    def test_max_drafts_limits_matching_messages(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            publisher = FakePublisher()
            messages = [
                MailMessage("1", "m1", "hello@tldrnewsletter.com", "TLDR: One", None, "Body"),
                MailMessage("2", "m2", "hello@tldrnewsletter.com", "TLDR: Two", None, "Body"),
            ]
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox(messages),
                state=StateStore(config.state_db),
                publisher=publisher,
            )

            results = pipeline.run(dry_run=False, limit=2, max_drafts=1)

        self.assertEqual(results[0].status, "created")
        self.assertEqual(results[1].status, "skipped")
        self.assertEqual(results[1].detail, "max drafts reached")
        self.assertEqual(len(publisher.published), 1)

    def test_empty_mailbox_returns_no_results(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = test_config(temp_dir + "/state.sqlite")
            pipeline = Pipeline(
                config,
                mailbox=FakeMailbox([]),
                state=StateStore(config.state_db),
                publisher=FakePublisher(),
            )

            results = pipeline.run(dry_run=True, limit=1)

        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
