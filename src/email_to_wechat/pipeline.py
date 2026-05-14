import logging
from typing import List

from .config import AppConfig
from .mail import ImapMailbox, parse_email
from .models import MailMessage, ProcessResult
from .parser import ParserRegistry
from .renderer import WeChatHTMLRenderer
from .rules import MailRule
from .state import StateStore
from .translator import OpenAICompatibleTranslator, TranslationError
from .wechat import WeChatDraftPublisher

LOGGER = logging.getLogger(__name__)


class Pipeline:
    def __init__(
        self,
        config: AppConfig,
        mailbox: ImapMailbox = None,
        state: StateStore = None,
        publisher: WeChatDraftPublisher = None,
    ) -> None:
        self.config = config
        self.mailbox = mailbox or ImapMailbox(config.imap)
        self.state = state or StateStore(config.state_db)
        self.publisher = publisher or WeChatDraftPublisher(config.wechat)
        self.rule = MailRule.from_config(config.mail_rule)
        self.parsers = ParserRegistry()
        self.translator = OpenAICompatibleTranslator(config.openai)
        self.renderer = WeChatHTMLRenderer()

    def run(self, dry_run: bool, limit: int, include_seen: bool = False) -> List[ProcessResult]:
        results = []
        messages = self.mailbox.fetch_recent(limit=limit, include_seen=include_seen)
        for message in messages:
            results.append(self.process_message(message, dry_run=dry_run))
        return results

    def process_message(self, message: MailMessage, dry_run: bool) -> ProcessResult:
        message_id = message.stable_id()
        if not self.rule.matches(message):
            return ProcessResult(message_id, message.subject, "skipped", "rule did not match")
        if self.state.is_processed(message_id):
            return ProcessResult(message_id, message.subject, "skipped", "already processed")

        try:
            parser = self.parsers.parser_for(message)
            article = parser.parse(message)
            try:
                article = self.translator.translate(article)
            except TranslationError as exc:
                LOGGER.warning("translation failed for %s: %s", message_id, exc)
            html = self.renderer.render(article)
            if dry_run:
                return ProcessResult(message_id, message.subject, "dry-run", "%d html chars" % len(html))

            draft = self.publisher.publish(article, html)
            self.state.mark_processed(
                message_id,
                message.subject,
                status="published",
                draft_media_id=draft.media_id,
            )
            return ProcessResult(message_id, message.subject, "created", draft.media_id)
        except Exception as exc:
            LOGGER.exception("failed to process message %s", message_id)
            self.state.mark_processed(message_id, message.subject, status="error", error=str(exc))
            return ProcessResult(message_id, message.subject, "error", str(exc))

    def render_sample(self, path: str) -> str:
        with open(path, "rb") as handle:
            message = parse_email(handle.read(), uid=path)
        parser = self.parsers.parser_for(message)
        article = parser.parse(message)
        try:
            article = self.translator.translate(article)
        except TranslationError as exc:
            LOGGER.warning("translation failed for sample %s: %s", path, exc)
        return self.renderer.render(article)
