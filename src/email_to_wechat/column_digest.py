import json
import logging
import re
import socket
import urllib.error
import urllib.request
from datetime import date, datetime, time
from html import escape
from typing import Any, Dict, List

from .briefing import NOISE_PATTERN, _dedupe_links, _strip_json_fence
from .config import OpenAIConfig
from .models import Article, ArticleItem, ColumnDigest, ColumnItem, ColumnSection, SourceCandidate
from .translator import TranslationError

LOGGER = logging.getLogger(__name__)

AI_PATTERN = re.compile(
    r"\b(ai|artificial intelligence|llm|gpt|openai|anthropic|claude|gemini|qwen|model|agent|"
    r"robot|inference|gpu|nvidia|hugging face|machine learning|deep learning)\b",
    re.IGNORECASE,
)
MONEY_PATTERN = re.compile(
    r"\b(web3|crypto|bitcoin|btc|ethereum|eth|stablecoin|token|defi|coinbase|funding|valuation|"
    r"acquisition|ipo|revenue|profit|market|stock|fintech|stripe|bank|payment)\b",
    re.IGNORECASE,
)


class ColumnDigestGenerator:
    def __init__(self, config: OpenAIConfig, timeout: int = 90) -> None:
        self.config = config
        self.timeout = timeout

    def generate(self, article: Article) -> ColumnDigest:
        candidates = self._candidate_items(article)
        LOGGER.info(
            "column digest candidates after filtering=%d ai=%d money=%d other=%d",
            len(candidates),
            sum(1 for item in candidates if item["bucket"] == "ai"),
            sum(1 for item in candidates if item["bucket"] == "money"),
            sum(1 for item in candidates if item["bucket"] == "other"),
        )
        if self.config.translation_enabled and self.config.api_key and candidates:
            try:
                return self._generate_with_model(article, candidates)
            except TranslationError as exc:
                LOGGER.warning("column digest generation failed: %s; using deterministic fallback", exc)
        return self._fallback_digest(article, candidates)

    def generate_from_sources(
        self,
        candidates: List[SourceCandidate],
        issue: str,
        date_from: date,
        date_to: date,
    ) -> ColumnDigest:
        article = Article(
            title="AI、金钱与碳基生物｜%s" % issue,
            source="multi-source",
            date=datetime.combine(date_to, time()) if date_to else None,
            digest="",
            sections=[],
            original_message_id="issue:%s" % issue,
            metadata={
                "date_from": date_from.isoformat() if date_from else "",
                "date_to": date_to.isoformat() if date_to else "",
            },
        )
        payload_candidates = self._source_candidate_items(candidates)
        LOGGER.info(
            "column source candidates selected=%d ai=%d money=%d other=%d",
            len(payload_candidates),
            sum(1 for item in payload_candidates if item["bucket"] == "ai"),
            sum(1 for item in payload_candidates if item["bucket"] == "money"),
            sum(1 for item in payload_candidates if item["bucket"] == "other"),
        )
        if self.config.translation_enabled and self.config.api_key and payload_candidates:
            try:
                return self._generate_with_model(article, payload_candidates)
            except TranslationError as exc:
                LOGGER.warning("column digest generation failed: %s; using deterministic fallback", exc)
        return self._fallback_digest(article, payload_candidates)

    def _candidate_items(self, article: Article) -> List[Dict[str, Any]]:
        candidates = []
        for section in article.sections:
            for item in section.items:
                if not self._is_useful_item(item):
                    continue
                text = "%s %s %s" % (section.title, item.title, item.summary)
                candidates.append(
                    {
                        "bucket": self._bucket_for(text),
                        "category": section.title,
                        "title": item.title,
                        "summary": item.summary,
                        "links": item.links[:3],
                    }
                )
        return candidates

    @staticmethod
    def _source_candidate_items(candidates: List[SourceCandidate]) -> List[Dict[str, Any]]:
        items = []
        for candidate in candidates:
            items.append(
                {
                    "bucket": candidate.category_hint or "other",
                    "category": candidate.source,
                    "title": candidate.title,
                    "summary": candidate.summary,
                    "links": [candidate.url] if candidate.url else [],
                    "source": candidate.source,
                    "score": candidate.score,
                    "published_at": candidate.published_at.isoformat() if candidate.published_at else "",
                }
            )
        return items

    @staticmethod
    def _is_useful_item(item: ArticleItem) -> bool:
        text = "%s %s" % (item.title, item.summary)
        if not text.strip():
            return False
        if NOISE_PATTERN.search(text):
            return False
        return True

    @staticmethod
    def _bucket_for(text: str) -> str:
        if AI_PATTERN.search(text):
            return "ai"
        if MONEY_PATTERN.search(text):
            return "money"
        return "other"

    def _generate_with_model(self, article: Article, candidates: List[Dict[str, Any]]) -> ColumnDigest:
        payload = self._payload(article, candidates)
        request = urllib.request.Request(
            self.config.endpoint(),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": "Bearer %s" % self.config.api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, json.JSONDecodeError) as exc:
            raise TranslationError(str(exc)) from exc
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise TranslationError("unexpected column digest response shape") from exc
        return self._digest_from_json(article, candidates, content)

    def _payload(self, article: Article, candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
        content = {
            "brand": "AI、金钱与碳基生物",
            "source_title": article.title,
            "source_date": article.date.isoformat() if article.date else "",
            "candidates": candidates[:36],
            "sections": [
                {"key": "ai", "title": "AI", "quota": "2-3"},
                {"key": "money", "title": "金钱", "quota": "1-2"},
                {"key": "carbon", "title": "碳基生物观察", "quota": "one commentary paragraph"},
            ],
        }
        return {
            "model": self.config.model,
            "temperature": 0.45,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are writing a Chinese WeChat column named 'AI、金钱与碳基生物'. "
                        "Use candidate tech-news items as factual input. Return only JSON with title, issue, intro, sections. "
                        "The output must have exactly three sections with keys ai, money, carbon. "
                        "AI section: 2-3 items about AI, models, tools, agents, research, infrastructure. "
                        "Money section: 1-2 items about Web3, markets, business, acquisitions, funding, commercialization. "
                        "Carbon section: no items; write a 150-300 Chinese-character commentary based on the first two sections. "
                        "The commentary can be witty and opinionated, but must not invent facts, give financial advice, or be vulgar. "
                        "Each news item must include title, summary, significance, source_indexes. "
                        "Readers must understand the news without opening links. Source indexes are 0-based candidate indexes."
                    ),
                },
                {"role": "user", "content": json.dumps(content, ensure_ascii=False)},
            ],
        }

    def _digest_from_json(
        self,
        article: Article,
        candidates: List[Dict[str, Any]],
        content: str,
    ) -> ColumnDigest:
        parsed = json.loads(_strip_json_fence(content))
        sections = []
        raw_sections = {}
        for section in parsed.get("sections", []):
            if isinstance(section, dict):
                raw_sections[section.get("key")] = section
        for key, title, subtitle in _section_specs():
            raw_section = raw_sections.get(key, {})
            items = []
            for raw_item in raw_section.get("items", []):
                links = []
                for index in raw_item.get("source_indexes", []):
                    if isinstance(index, int) and 0 <= index < len(candidates):
                        links.extend(candidates[index].get("links", []))
                items.append(
                    ColumnItem(
                        title=raw_item.get("title", "科技动态"),
                        summary=raw_item.get("summary", ""),
                        significance=raw_item.get("significance", ""),
                        source_links=_dedupe_links(links),
                    )
                )
            sections.append(
                ColumnSection(
                    key=key,
                    title=title,
                    subtitle=subtitle,
                    items=items,
                    commentary=raw_section.get("commentary", ""),
                )
            )
        if not sections[0].items and not sections[1].items:
            raise TranslationError("column digest response did not include news items")
        return ColumnDigest(
            title=parsed.get("title") or self._default_title(article),
            issue=parsed.get("issue") or self._issue(article),
            date=article.date,
            intro=parsed.get("intro") or "今天继续观察 AI、金钱和碳基生物之间的互相拉扯。",
            sections=sections,
            source=article.source,
            original_message_id=article.original_message_id,
            metadata=dict(article.metadata, column_digest="true", generated_by="model"),
        )

    def _fallback_digest(self, article: Article, candidates: List[Dict[str, Any]]) -> ColumnDigest:
        ai_items = [item for item in candidates if item["bucket"] == "ai"][:3]
        money_items = [item for item in candidates if item["bucket"] == "money"][:2]
        sections = [
            ColumnSection("ai", "🤖 一、AI", "硅基的狂欢", [_fallback_item(item) for item in ai_items]),
            ColumnSection("money", "💰 二、金钱", "印钞机与游乐场", [_fallback_item(item) for item in money_items]),
            ColumnSection(
                "carbon",
                "🧬 三、碳基生物观察",
                "我的碎碎念",
                [],
                "今天的信号很直白：AI 继续往前冲，钱继续寻找故事，碳基生物继续在工具和焦虑之间横跳。建议人工审核后再发布。",
            ),
        ]
        return ColumnDigest(
            title=self._default_title(article),
            issue=self._issue(article),
            date=article.date,
            intro="今天从 TLDR 候选条目里挑出 AI 与金钱相关动态，作为栏目草稿。",
            sections=sections,
            source=article.source,
            original_message_id=article.original_message_id,
            metadata=dict(article.metadata, column_digest="true", generated_by="fallback"),
        )

    @staticmethod
    def _default_title(article: Article) -> str:
        return "AI、金钱与碳基生物｜%s" % ColumnDigestGenerator._issue(article)

    @staticmethod
    def _issue(article: Article) -> str:
        if article.date:
            return article.date.strftime("%Y-%m-%d")
        return "今日情报"


class ColumnDigestHTMLRenderer:
    def render(self, digest: ColumnDigest) -> str:
        pieces = [
            '<section style="margin:0 auto;padding:0 2px;color:#1f2937;font-size:16px;'
            'line-height:1.78;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;">',
            '<p style="margin:0 0 8px;font-size:22px;line-height:1.35;font-weight:700;color:#111827;">%s</p>'
            % escape(digest.title),
            '<p style="margin:0 0 18px;color:#6b7280;font-size:13px;">今日情报系列：%s</p>'
            % escape(digest.issue),
        ]
        if digest.intro:
            pieces.append(
                '<section style="margin:0 0 22px;padding:12px 14px;border-left:4px solid #111827;'
                'background:#f8fafc;color:#374151;"><p style="margin:0;">%s</p></section>'
                % escape(digest.intro)
            )
        for section in digest.sections:
            pieces.append(self._render_section(section))
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_section(self, section: ColumnSection) -> str:
        pieces = [
            '<section style="margin:28px 0 0;">',
            '<p style="margin:0 0 4px;font-size:18px;font-weight:700;color:#111827;">%s</p>'
            % escape(section.title),
            '<p style="margin:0 0 14px;color:#6b7280;font-size:13px;">%s</p>' % escape(section.subtitle),
        ]
        if section.commentary:
            pieces.append(
                '<section style="margin:0 0 18px;padding:14px;background:#fff7ed;border:1px solid #fed7aa;'
                'border-radius:6px;color:#7c2d12;"><p style="margin:0;">%s</p></section>'
                % escape(section.commentary)
            )
        for index, item in enumerate(section.items, start=1):
            pieces.append(self._render_item(index, item))
        if not section.items and not section.commentary:
            pieces.append('<p style="margin:0 0 12px;color:#6b7280;">今日暂无高价值信号。</p>')
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_item(self, index: int, item: ColumnItem) -> str:
        pieces = [
            '<section style="margin:0 0 18px;padding:14px 14px 12px;background:#ffffff;'
            'border:1px solid #e5e7eb;border-radius:6px;">',
            '<p style="margin:0 0 8px;font-weight:700;color:#111827;">'
            '<span style="color:#111827;">%02d.</span> %s</p>' % (index, escape(item.title)),
            '<p style="margin:0 0 8px;color:#374151;">%s</p>' % escape(item.summary),
        ]
        if item.significance:
            pieces.append(
                '<p style="margin:0 0 10px;color:#4b5563;"><strong>为什么重要：</strong>%s</p>'
                % escape(item.significance)
            )
        if item.source_links:
            links = []
            for link_index, link in enumerate(item.source_links, start=1):
                links.append(
                    '<a href="%s" style="color:#2563eb;text-decoration:none;">来源%s</a>'
                    % (escape(link, quote=True), link_index)
                )
            pieces.append('<p style="margin:0;color:#6b7280;font-size:13px;">%s</p>' % "  ".join(links))
        pieces.append("</section>")
        return "\n".join(pieces)


def _section_specs():
    return (
        ("ai", "🤖 一、AI", "硅基的狂欢"),
        ("money", "💰 二、金钱", "印钞机与游乐场"),
        ("carbon", "🧬 三、碳基生物观察", "我的碎碎念"),
    )


def _fallback_item(candidate: Dict[str, Any]) -> ColumnItem:
    return ColumnItem(
        title=candidate["title"] or "科技动态",
        summary=candidate["summary"],
        significance="这条动态来自候选源，建议人工审核后再发布。",
        source_links=candidate["links"],
    )
