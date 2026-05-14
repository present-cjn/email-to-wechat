import json
import logging
import re
import socket
import urllib.error
import urllib.request
from datetime import datetime
from html import escape
from typing import Any, Dict, List

from .config import OpenAIConfig
from .models import Article, ArticleItem, Briefing, BriefingItem
from .translator import TranslationError

LOGGER = logging.getLogger(__name__)

NOISE_PATTERN = re.compile(
    r"\b(sponsor|sponsored|advertis|webinar|livestream|course|sale|discount|badge|ebook|whitepaper|"
    r"newsletter|unsubscribe|promotion|trial|register|join us|hiring)\b",
    re.IGNORECASE,
)


def _format_title_date(value: datetime) -> str:
    return value.strftime("%Y-%m-%d")


class BriefingGenerator:
    def __init__(self, config: OpenAIConfig, timeout: int = 90) -> None:
        self.config = config
        self.timeout = timeout

    def generate(self, article: Article) -> Briefing:
        candidates = self._candidate_items(article)
        LOGGER.info("briefing candidates after filtering=%d", len(candidates))
        if self.config.translation_enabled and self.config.api_key and candidates:
            try:
                return self._generate_with_model(article, candidates)
            except TranslationError as exc:
                LOGGER.warning("briefing generation failed: %s", exc)
                raise
        return self._fallback_briefing(article, candidates)

    def _candidate_items(self, article: Article) -> List[Dict[str, Any]]:
        candidates = []
        for section in article.sections:
            for item in section.items:
                if not self._is_useful_item(item):
                    continue
                candidates.append(
                    {
                        "category": section.title,
                        "title": item.title,
                        "summary": item.summary,
                        "links": item.links[:3],
                    }
                )
        return candidates

    @staticmethod
    def _is_useful_item(item: ArticleItem) -> bool:
        text = "%s %s" % (item.title, item.summary)
        if not text.strip():
            return False
        if NOISE_PATTERN.search(text):
            return False
        return True

    def _generate_with_model(self, article: Article, candidates: List[Dict[str, Any]]) -> Briefing:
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
            raise TranslationError("unexpected briefing response shape") from exc
        return self._briefing_from_json(article, candidates, content)

    def _payload(self, article: Article, candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
        content = {
            "source_title": article.title,
            "source_date": article.date.isoformat() if article.date else "",
            "candidates": candidates[:30],
        }
        return {
            "model": self.config.model,
            "temperature": 0.3,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are an editor writing a Chinese WeChat daily technology briefing. "
                        "Use the candidate English newsletter items as source material. "
                        "Do not translate mechanically. Select the most important 6 to 10 items, merge duplicates, "
                        "and write self-contained Chinese news briefs. Readers should understand each item without opening links. "
                        "Filter ads, sponsored posts, webinars, courses, discounts, hiring, and weak marketing content. "
                        "Return only JSON with title, overview, items. "
                        "Each item must include title, summary, significance, category, source_indexes. "
                        "source_indexes are 0-based indexes into the input candidates. Do not invent facts."
                    ),
                },
                {"role": "user", "content": json.dumps(content, ensure_ascii=False)},
            ],
        }

    def _briefing_from_json(
        self,
        article: Article,
        candidates: List[Dict[str, Any]],
        content: str,
    ) -> Briefing:
        parsed = json.loads(_strip_json_fence(content))
        items = []
        for raw_item in parsed.get("items", []):
            links = []
            for index in raw_item.get("source_indexes", []):
                if isinstance(index, int) and 0 <= index < len(candidates):
                    links.extend(candidates[index].get("links", []))
            items.append(
                BriefingItem(
                    title=raw_item.get("title", "科技动态"),
                    summary=raw_item.get("summary", ""),
                    significance=raw_item.get("significance", ""),
                    category=raw_item.get("category", "科技"),
                    source_links=_dedupe_links(links),
                )
            )
        if not items:
            raise TranslationError("briefing response did not include items")
        return Briefing(
            title=parsed.get("title") or self._default_title(article),
            date=article.date,
            overview=parsed.get("overview") or article.digest,
            items=items,
            source=article.source,
            original_message_id=article.original_message_id,
            metadata=dict(article.metadata, briefing="true", generated_by="model"),
        )

    def _fallback_briefing(self, article: Article, candidates: List[Dict[str, Any]]) -> Briefing:
        items = []
        for candidate in candidates[:10]:
            items.append(
                BriefingItem(
                    title=candidate["title"] or "科技动态",
                    summary=candidate["summary"],
                    significance="这条动态来自 TLDR 候选源，建议人工审核后再发布。",
                    category=candidate["category"],
                    source_links=candidate["links"],
                )
            )
        return Briefing(
            title=self._default_title(article),
            date=article.date,
            overview="以下是从 TLDR 候选条目中筛选出的科技动态，适合进一步人工审核。",
            items=items,
            source=article.source,
            original_message_id=article.original_message_id,
            metadata=dict(article.metadata, briefing="true", generated_by="fallback"),
        )

    @staticmethod
    def _default_title(article: Article) -> str:
        if article.date:
            return "每日科技前沿｜%s" % _format_title_date(article.date)
        return "每日科技前沿"


class BriefingHTMLRenderer:
    def render(self, briefing: Briefing) -> str:
        pieces = [
            '<section style="margin:0 auto;padding:0 2px;color:#1f2937;font-size:16px;'
            'line-height:1.78;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;">',
            '<p style="margin:0 0 10px;font-size:22px;line-height:1.35;font-weight:700;color:#111827;">%s</p>'
            % escape(briefing.title),
        ]
        if briefing.overview:
            pieces.append(
                '<section style="margin:0 0 22px;padding:12px 14px;border-left:4px solid #2563eb;'
                'background:#f8fafc;color:#374151;"><p style="margin:0;">%s</p></section>'
                % escape(briefing.overview)
            )
        for index, item in enumerate(briefing.items, start=1):
            pieces.append(self._render_item(index, item))
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_item(self, index: int, item: BriefingItem) -> str:
        pieces = [
            '<section style="margin:0 0 20px;padding:14px 14px 12px;background:#ffffff;'
            'border:1px solid #e5e7eb;border-radius:6px;">',
            '<p style="margin:0 0 6px;color:#6b7280;font-size:13px;">%s</p>' % escape(item.category),
            '<p style="margin:0 0 8px;font-weight:700;color:#111827;">'
            '<span style="color:#2563eb;">%02d.</span> %s</p>' % (index, escape(item.title)),
            '<p style="margin:0 0 8px;color:#374151;">%s</p>' % escape(item.summary),
        ]
        if item.significance:
            pieces.append(
                '<p style="margin:0 0 10px;color:#4b5563;"><strong>看点：</strong>%s</p>'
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


def _strip_json_fence(content: str) -> str:
    stripped = content.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    return stripped


def _dedupe_links(links: List[str]) -> List[str]:
    deduped = []
    seen = set()
    for link in links:
        if link and link not in seen:
            deduped.append(link)
            seen.add(link)
    return deduped
