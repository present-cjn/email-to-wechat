import logging
from datetime import date
from typing import Any, Dict, List, Optional

from .aggregator import CandidateAggregator, normalize_url
from .artifacts import RunArtifactWriter
from .briefing import BriefingGenerator, BriefingHTMLRenderer
from .column_digest import ColumnDigestGenerator, ColumnDigestHTMLRenderer
from .config import AppConfig
from .mail import ImapMailbox, parse_email
from .models import ColumnDigest, MailMessage, ProcessResult, SourceCandidate
from .parser import ParserRegistry
from .renderer import WeChatHTMLRenderer
from .rules import MailRule
from .sources import MultiSourceFetcher
from .state import StateStore
from .translator import OpenAICompatibleTranslator, TranslationError
from .wechat import WeChatDraftPublisher

LOGGER = logging.getLogger(__name__)


def _build_publish_report(
    issue: str,
    date_from: date,
    date_to: date,
    digest: ColumnDigest,
    html: str,
    raw_candidates: List[SourceCandidate],
    selected_candidates: List[SourceCandidate],
    wechat_missing_fields: List[str],
    allow_fallback_draft: bool,
    preview_html: str,
) -> Dict[str, Any]:
    generated_by = digest.metadata.get("generated_by", "")
    blocking_reasons = []
    if generated_by == "fallback" and not allow_fallback_draft:
        blocking_reasons.append("model generation fell back; real WeChat draft is refused unless --allow-fallback-draft is set")
    if wechat_missing_fields:
        blocking_reasons.append("missing WeChat config: %s" % ", ".join(wechat_missing_fields))
    if not html.strip():
        blocking_reasons.append("rendered HTML is empty")
    if len(html) > WeChatDraftPublisher.MAX_CONTENT_CHARS:
        blocking_reasons.append(
            "rendered HTML is too long: %d chars > %d chars"
            % (len(html), WeChatDraftPublisher.MAX_CONTENT_CHARS)
        )
    return {
        "issue": issue,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "title": digest.title,
        "title_chars": len(digest.title),
        "digest_chars": len(digest.intro),
        "html_chars": len(html),
        "generated_by": generated_by,
        "can_create_draft": not blocking_reasons,
        "blocking_reasons": blocking_reasons,
        "raw_candidates": len(raw_candidates),
        "selected_candidates": len(selected_candidates),
        "raw_by_source": _count_by_source(raw_candidates),
        "selected_by_source": _count_by_source(selected_candidates),
        "sections": [
            {
                "key": section.key,
                "title": section.title,
                "items": len(section.items),
                "has_commentary": bool(section.commentary.strip()),
            }
            for section in digest.sections
        ],
        "preview_html": preview_html,
    }


def _count_by_source(candidates: List[SourceCandidate]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for candidate in candidates:
        counts[candidate.source] = counts.get(candidate.source, 0) + 1
    return counts


class Pipeline:
    def __init__(
        self,
        config: AppConfig,
        mailbox: ImapMailbox = None,
        state: StateStore = None,
        publisher: WeChatDraftPublisher = None,
        source_fetcher: MultiSourceFetcher = None,
    ) -> None:
        self.config = config
        self.mailbox = mailbox or ImapMailbox(config.imap)
        self.state = state or StateStore(config.state_db)
        self.publisher = publisher or WeChatDraftPublisher(config.wechat)
        self.source_fetcher = source_fetcher or MultiSourceFetcher(config=config.sources)
        self.rule = MailRule.from_config(config.mail_rule)
        self.parsers = ParserRegistry()
        self.translator = OpenAICompatibleTranslator(config.openai)
        self.renderer = WeChatHTMLRenderer()
        self.briefing_generator = BriefingGenerator(config.openai)
        self.briefing_renderer = BriefingHTMLRenderer()
        self.column_generator = ColumnDigestGenerator(config.openai)
        self.column_renderer = ColumnDigestHTMLRenderer()

    def run_column(
        self,
        dry_run: bool,
        issue: str,
        date_from: date,
        date_to: date,
        limit_per_source: int = 20,
        max_candidates: int = 36,
        include_used: bool = False,
        ignore_state: bool = False,
        include_tldr: bool = True,
        mail_limit: int = 20,
        save_run: bool = False,
        runs_dir: str = ".runs/column",
        allow_fallback_draft: bool = False,
    ) -> List[ProcessResult]:
        issue_key = "column:%s" % issue
        LOGGER.info(
            "starting column run dry_run=%s issue=%s date_from=%s date_to=%s limit_per_source=%s max_candidates=%s include_used=%s ignore_state=%s include_tldr=%s save_run=%s runs_dir=%s allow_fallback_draft=%s",
            dry_run,
            issue,
            date_from,
            date_to,
            limit_per_source,
            max_candidates,
            include_used,
            ignore_state,
            include_tldr,
            save_run,
            runs_dir,
            allow_fallback_draft,
        )
        if not ignore_state and self.state.is_issue_published(issue_key):
            LOGGER.info("skipping issue=%s: already published", issue)
            return [ProcessResult(issue_key, "AI、金钱与碳基生物｜%s" % issue, "skipped", "already published")]

        try:
            candidates = self.source_fetcher.fetch(date_from=date_from, date_to=date_to, limit_per_source=limit_per_source)
            if include_tldr:
                candidates.extend(self._fetch_tldr_candidates(date_from, date_to, mail_limit))
            raw_candidates = list(candidates)
            aggregator = CandidateAggregator(is_used_url=self.state.is_used_url, is_used_key=self.state.is_used_key)
            selected = aggregator.aggregate(
                raw_candidates,
                date_from=date_from,
                date_to=date_to,
                max_candidates=max_candidates,
                include_used=include_used or ignore_state,
            )
            if not selected:
                LOGGER.info("skipping issue=%s: no usable source candidates", issue)
                return [ProcessResult(issue_key, "AI、金钱与碳基生物｜%s" % issue, "skipped", "no usable source candidates")]

            digest = self.column_generator.generate_from_sources(selected, issue, date_from, date_to)
            html = self.column_renderer.render(digest)
            artifact_dir = ""
            publish_report = _build_publish_report(
                issue=issue,
                date_from=date_from,
                date_to=date_to,
                digest=digest,
                html=html,
                raw_candidates=raw_candidates,
                selected_candidates=selected,
                wechat_missing_fields=self.config.wechat.missing_fields(),
                allow_fallback_draft=allow_fallback_draft,
                preview_html="",
            )
            if save_run:
                response_raw = self.column_generator.last_model_content or self.column_generator.last_http_response_raw
                artifact_writer = RunArtifactWriter(runs_dir)
                artifact_dir = artifact_writer.write_column_run(
                    issue=issue,
                    date_from=date_from,
                    date_to=date_to,
                    raw_candidates=raw_candidates,
                    selected_candidates=selected,
                    dedupe_report=aggregator.last_dedupe_report,
                    digest=digest,
                    html=html,
                    model_payload=self.column_generator.last_model_payload,
                    model_response_raw=response_raw,
                    model_response_json=self.column_generator.last_model_json,
                    model_error=self.column_generator.last_error,
                    publish_report=dict(publish_report, preview_html="preview.html"),
                )
                LOGGER.info("saved column run artifacts to %s", artifact_dir)
            LOGGER.info(
                "generated scheduled column issue=%s title=%r sections=%d html_chars=%d generated_by=%s",
                issue,
                digest.title,
                len(digest.sections),
                len(html),
                digest.metadata.get("generated_by", ""),
            )
            if dry_run:
                detail = "%d html chars, generated_by=%s" % (len(html), digest.metadata.get("generated_by", "unknown"))
                if artifact_dir:
                    detail += ", artifacts=%s, preview=%s/preview.html, report=%s/publish_report.txt" % (
                        artifact_dir,
                        artifact_dir,
                        artifact_dir,
                    )
                return [ProcessResult(issue_key, digest.title, "dry-run", detail)]

            if digest.metadata.get("generated_by") == "fallback" and not allow_fallback_draft:
                detail = "fallback draft refused"
                if artifact_dir:
                    detail += ", artifacts=%s, report=%s/publish_report.txt" % (artifact_dir, artifact_dir)
                LOGGER.warning("refusing to create WeChat draft for issue=%s because generated_by=fallback", issue)
                return [ProcessResult(issue_key, digest.title, "skipped", detail)]

            LOGGER.info("creating WeChat draft for issue=%s", issue)
            draft = self.publisher.publish(digest.to_article(), html)
            if save_run and artifact_dir:
                artifact_writer.write_publish_result(
                    artifact_dir,
                    {
                        "issue": issue,
                        "title": digest.title,
                        "status": "created",
                        "media_id": draft.media_id,
                    },
                )
            used_urls = [normalize_url(candidate.url) for candidate in selected]
            used_keys = [
                candidate.metadata.get("stable_key") or normalize_url(candidate.url) or candidate.stable_key()
                for candidate in selected
                if candidate.content_type != "market_snapshot"
            ]
            self.state.mark_issue(
                issue_key,
                digest.title,
                date_from.isoformat(),
                date_to.isoformat(),
                status="published",
                draft_media_id=draft.media_id,
            )
            self.state.mark_used_urls(issue_key, used_urls)
            self.state.mark_used_keys(issue_key, used_keys)
            LOGGER.info("created WeChat draft for issue=%s media_id=%s used_urls=%d used_keys=%d", issue, draft.media_id, len(used_urls), len(used_keys))
            detail = draft.media_id
            if artifact_dir:
                detail += ", artifacts=%s, report=%s/publish_report.txt" % (artifact_dir, artifact_dir)
            return [ProcessResult(issue_key, digest.title, "created", detail)]
        except Exception as exc:
            LOGGER.exception("failed to run column issue=%s", issue)
            self.state.mark_issue(
                issue_key,
                "AI、金钱与碳基生物｜%s" % issue,
                date_from.isoformat(),
                date_to.isoformat(),
                status="error",
                error=str(exc),
            )
            return [ProcessResult(issue_key, "AI、金钱与碳基生物｜%s" % issue, "error", str(exc))]

    def _fetch_tldr_candidates(self, date_from: date, date_to: date, limit: int) -> List[SourceCandidate]:
        LOGGER.info("fetching TLDR fallback emails date_from=%s date_to=%s limit=%d", date_from, date_to, limit)
        messages = self.mailbox.fetch_recent(limit=limit, include_seen=True, date_from=date_from, date_to=date_to)
        candidates = []
        for message in messages:
            if not self.rule.matches(message):
                continue
            parser = self.parsers.parser_for(message)
            article = parser.parse(message)
            for section in article.sections:
                for item in section.items:
                    candidates.append(
                        SourceCandidate(
                            source="tldr",
                            title=item.title,
                            summary=item.summary,
                            url=item.links[0] if item.links else "",
                            published_at=article.date,
                            score=5.0,
                        )
                    )
        LOGGER.info("extracted %d TLDR fallback candidates", len(candidates))
        return candidates

    def run(
        self,
        dry_run: bool,
        limit: int,
        include_seen: bool = False,
        max_drafts: Optional[int] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        ignore_state: bool = False,
        mode: str = "article",
    ) -> List[ProcessResult]:
        LOGGER.info(
            "starting pipeline dry_run=%s limit=%s include_seen=%s max_drafts=%s date_from=%s date_to=%s ignore_state=%s mode=%s",
            dry_run,
            limit,
            include_seen,
            max_drafts,
            date_from,
            date_to,
            ignore_state,
            mode,
        )
        results = []
        messages = self.mailbox.fetch_recent(
            limit=limit,
            include_seen=include_seen,
            date_from=date_from,
            date_to=date_to,
        )
        LOGGER.info("mailbox returned %d messages", len(messages))
        draft_candidates = 0
        for message in messages:
            if self._is_processable_match(message, ignore_state=ignore_state):
                if max_drafts is not None and draft_candidates >= max_drafts:
                    LOGGER.info(
                        "skipping message id=%s: max_drafts=%s reached",
                        message.stable_id(),
                        max_drafts,
                    )
                    results.append(
                        ProcessResult(message.stable_id(), message.subject, "skipped", "max drafts reached")
                    )
                    continue
                draft_candidates += 1
            results.append(self.process_message(message, dry_run=dry_run, ignore_state=ignore_state, mode=mode))
        LOGGER.info("pipeline finished with %d results", len(results))
        return results

    def _is_processable_match(self, message: MailMessage, ignore_state: bool) -> bool:
        message_id = message.stable_id()
        return self.rule.matches(message) and (ignore_state or not self.state.is_processed(message_id))

    def process_message(
        self,
        message: MailMessage,
        dry_run: bool,
        ignore_state: bool = False,
        mode: str = "article",
    ) -> ProcessResult:
        message_id = message.stable_id()
        LOGGER.info("processing message id=%s subject=%r sender=%r", message_id, message.subject, message.sender)
        if not self.rule.matches(message):
            LOGGER.info("skipping message id=%s: rule did not match", message_id)
            return ProcessResult(message_id, message.subject, "skipped", "rule did not match")
        if not ignore_state and self.state.is_processed(message_id):
            LOGGER.info("skipping message id=%s: already processed", message_id)
            return ProcessResult(message_id, message.subject, "skipped", "already processed")

        try:
            parser = self.parsers.parser_for(message)
            LOGGER.info("selected parser=%s for message id=%s", parser.name, message_id)
            article = parser.parse(message)
            LOGGER.info("parsed article title=%r sections=%d", article.title, len(article.sections))
            if mode == "column":
                digest = self.column_generator.generate(article)
                html = self.column_renderer.render(digest)
                article_for_publish = digest.to_article()
                LOGGER.info(
                    "generated column digest title=%r sections=%d html_chars=%d",
                    digest.title,
                    len(digest.sections),
                    len(html),
                )
            elif mode == "briefing":
                briefing = self.briefing_generator.generate(article)
                html = self.briefing_renderer.render(briefing)
                article_for_publish = briefing.to_article()
                LOGGER.info(
                    "generated briefing title=%r items=%d html_chars=%d",
                    briefing.title,
                    len(briefing.items),
                    len(html),
                )
            else:
                try:
                    if self.config.openai.translation_enabled:
                        LOGGER.info(
                            "translation enabled for message id=%s model=%s",
                            message_id,
                            self.config.openai.model,
                        )
                    else:
                        LOGGER.info("translation disabled for message id=%s", message_id)
                    article = self.translator.translate(article)
                except TranslationError as exc:
                    LOGGER.warning("translation failed for %s: %s", message_id, exc)
                html = self.renderer.render(article)
                article_for_publish = article
            LOGGER.info("rendered message id=%s html_chars=%d", message_id, len(html))
            if dry_run:
                return ProcessResult(message_id, message.subject, "dry-run", "%d html chars" % len(html))

            LOGGER.info("creating WeChat draft for message id=%s", message_id)
            draft = self.publisher.publish(article_for_publish, html)
            LOGGER.info("created WeChat draft for message id=%s media_id=%s", message_id, draft.media_id)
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

    def render_sample(self, path: str, mode: str = "article") -> str:
        with open(path, "rb") as handle:
            message = parse_email(handle.read(), uid=path)
        parser = self.parsers.parser_for(message)
        article = parser.parse(message)
        if mode == "column":
            digest = self.column_generator.generate(article)
            return self.column_renderer.render(digest)
        if mode == "briefing":
            briefing = self.briefing_generator.generate(article)
            return self.briefing_renderer.render(briefing)
        try:
            article = self.translator.translate(article)
        except TranslationError as exc:
            LOGGER.warning("translation failed for sample %s: %s", path, exc)
        return self.renderer.render(article)
