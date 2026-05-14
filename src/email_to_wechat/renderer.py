import re
from datetime import datetime
from html import escape
from typing import List

from .models import Article, ArticleItem, ArticleSection

URL_PATTERN = re.compile(r"https?://[^\s)>\]]+")


def _format_date(value: datetime) -> str:
    return value.strftime("%Y-%m-%d")


def _paragraphs(text: str) -> List[str]:
    return [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]


def _render_text(text: str) -> str:
    text = URL_PATTERN.sub("", text or "")
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return escape(text.strip())


class WeChatHTMLRenderer:
    def render(self, article: Article) -> str:
        pieces = [
            '<section style="margin:0 auto;padding:0 2px;color:#1f2937;'
            'font-size:16px;line-height:1.78;font-family:-apple-system,'
            'BlinkMacSystemFont,Segoe UI,sans-serif;">'
        ]
        pieces.append(
            '<p style="margin:0 0 10px;font-size:22px;line-height:1.35;font-weight:700;color:#111827;">%s</p>'
            % escape(article.title)
        )
        meta = []
        if article.source:
            meta.append("来源：%s" % article.source)
        if article.date:
            meta.append(_format_date(article.date))
        if meta:
            pieces.append(
                '<p style="margin:0 0 18px;color:#6b7280;font-size:13px;">%s</p>'
                % escape("  |  ".join(meta))
            )
        if article.digest:
            pieces.append(
                '<section style="margin:0 0 22px;padding:12px 14px;border-left:4px solid #16a34a;'
                'background:#f8fafc;color:#374151;">'
                '<p style="margin:0;">%s</p></section>'
                % _render_text(article.digest)
            )
        for section in article.sections:
            pieces.append(self._render_section(section))
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_section(self, section: ArticleSection) -> str:
        pieces = [
            '<section style="margin:26px 0 0;">',
            '<p style="margin:0 0 14px;padding:0 0 8px;border-bottom:1px solid #e5e7eb;'
            'font-size:18px;font-weight:700;color:#111827;">%s</p>' % escape(section.title),
        ]
        if section.items:
            for index, item in enumerate(section.items, start=1):
                pieces.append(self._render_item(item, index))
        else:
            for index, paragraph in enumerate(_paragraphs(section.body), start=1):
                links = _extract_links(paragraph)
                item = ArticleItem(title="资讯 %d" % index, summary=paragraph, links=links)
                pieces.append(self._render_item(item, index))
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_item(self, item: ArticleItem, index: int) -> str:
        pieces = [
            '<section style="margin:0 0 18px;padding:14px 14px 12px;background:#ffffff;'
            'border:1px solid #e5e7eb;border-radius:6px;">',
            '<p style="margin:0 0 8px;font-weight:700;color:#111827;">'
            '<span style="color:#16a34a;">%02d.</span> %s</p>' % (index, _render_text(item.title)),
        ]
        if item.summary:
            pieces.append(
                '<p style="margin:0 0 10px;color:#374151;">%s</p>' % _render_text(item.summary)
            )
        if item.links:
            links = []
            for link_index, link in enumerate(item.links, start=1):
                links.append(
                    '<a href="%s" style="color:#2563eb;text-decoration:none;">来源%s</a>'
                    % (escape(link, quote=True), link_index)
                )
            pieces.append(
                '<p style="margin:0;color:#6b7280;font-size:13px;">%s</p>'
                % "  ".join(links)
            )
        pieces.append("</section>")
        return "\n".join(pieces)


def _extract_links(text: str) -> List[str]:
    links = []
    seen = set()
    for raw_link in URL_PATTERN.findall(text or ""):
        link = raw_link.rstrip(".,;:")
        if link not in seen:
            links.append(link)
            seen.add(link)
    return links
