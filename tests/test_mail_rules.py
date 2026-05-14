import unittest
from email.message import EmailMessage

from email_to_wechat.config import MailRuleConfig
from email_to_wechat.mail import parse_email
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


if __name__ == "__main__":
    unittest.main()
