import unittest
from email.message import EmailMessage
from unittest.mock import Mock, patch

from email_to_wechat.config import MailRuleConfig
from email_to_wechat.config import ImapConfig
from email_to_wechat.mail import ImapMailbox, parse_email
from email_to_wechat.models import MailMessage
from email_to_wechat.rules import MailRule


class MailParsingTests(unittest.TestCase):
    def test_parse_email_decodes_headers_and_text(self):
        message = EmailMessage()
        message["From"] = "TLDR <hello@tldrnewsletter.com>"
        message["Subject"] = "TLDR Web Dev"
        message["Message-ID"] = "<abc@example.com>"
        message.set_content("Hello\nWorld")

        parsed = parse_email(message.as_bytes(), uid="42")

        self.assertEqual(parsed.message_id, "abc@example.com")
        self.assertEqual(parsed.uid, "42")
        self.assertIn("tldrnewsletter", parsed.sender.lower())
        self.assertEqual(parsed.subject, "TLDR Web Dev")
        self.assertIn("Hello", parsed.text)


class MailRuleTests(unittest.TestCase):
    def test_matches_sender_or_subject(self):
        rule = MailRule.from_config(MailRuleConfig(from_contains="tldr", subject_contains="weekly"))
        message = MailMessage("1", "m1", "hello@other.com", "Weekly Update", None, "body")

        self.assertTrue(rule.matches(message))

    def test_match_all_overrides_filters(self):
        rule = MailRule.from_config(MailRuleConfig(match_all=True))
        message = MailMessage("1", "m1", "sender", "subject", None, "body")

        self.assertTrue(rule.matches(message))

    def test_rejects_non_matching_message(self):
        rule = MailRule.from_config(MailRuleConfig(from_contains="tldr", subject_contains="tldr"))
        message = MailMessage("1", "m1", "sender", "subject", None, "body")

        self.assertFalse(rule.matches(message))


class ImapMailboxTests(unittest.TestCase):
    def test_fetch_recent_uses_body_peek_to_avoid_marking_seen(self):
        message = EmailMessage()
        message["From"] = "TLDR <hello@tldrnewsletter.com>"
        message["Subject"] = "TLDR Test"
        message["Message-ID"] = "<imap-test@example.com>"
        message.set_content("Body")

        client = Mock()
        client.__enter__ = Mock(return_value=client)
        client.__exit__ = Mock(return_value=None)
        client.login.return_value = ("OK", [])
        client.select.return_value = ("OK", [])
        client.uid.side_effect = [
            ("OK", [b"123"]),
            ("OK", [(b"123 (BODY[] {1}", message.as_bytes())]),
        ]

        with patch("imaplib.IMAP4_SSL", return_value=client):
            mailbox = ImapMailbox(ImapConfig("imap.example.com", 993, "user", "pass"))
            messages = mailbox.fetch_recent(limit=1)

        self.assertEqual(messages[0].message_id, "imap-test@example.com")
        self.assertEqual(client.uid.call_args_list[1][0], ("fetch", "123", "(BODY.PEEK[])"))


if __name__ == "__main__":
    unittest.main()
