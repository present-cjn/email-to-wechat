import re
from datetime import datetime
from html import escape
from typing import List

from .models import Article, ArticleSection


def _format_date(value: datetime) -> str:
    return value.strftime("%Y-%m-%d")


def _paragraphs(text: str) -> List[str]:
    return [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]


def _render_text(text: str) -> str:
    escaped = escape(text)
    return re.sub(
        r"(https?://[^\s<]+)",
        r'<a href="\1">\1</a>',
        escaped,
    )


class WeChatHTMLRenderer:
    def render(self, article: Article) -> str:
        pieces = [
            '<section style="font-family: -apple-system, BlinkMacSystemFont, '
            "Segoe UI, sans-serif; color: #1f2328; line-height: 1.75; "
            'font-size: 16px;">'
        ]
        pieces.append(
            '<h1 style="font-size: 22px; line-height: 1.35; margin: 0 0 12px;">%s</h1>'
            % escape(article.title)
        )
        meta = []
        if article.source:
            meta.append(article.source)
        if article.date:
            meta.append(_format_date(article.date))
        if meta:
            pieces.append(
                '<p style="color: #6a737d; font-size: 13px; margin: 0 0 20px;">%s</p>'
                % escape(" · ".join(meta))
            )
        if article.digest:
            pieces.append(
                '<blockquote style="border-left: 3px solid #07c160; padding-left: 12px; '
                'margin: 0 0 22px; color: #4b5563;">%s</blockquote>'
                % escape(article.digest)
            )
        for section in article.sections:
            pieces.append(self._render_section(section))
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_section(self, section: ArticleSection) -> str:
        pieces = [
            '<section style="margin: 24px 0 0;">',
            '<h2 style="font-size: 18px; margin: 0 0 10px; border-bottom: 1px solid #e5e7eb; '
            'padding-bottom: 6px;">%s</h2>' % escape(section.title),
        ]
        for paragraph in _paragraphs(section.body):
            if paragraph.startswith("- "):
                items = [line[2:].strip() for line in paragraph.splitlines() if line.startswith("- ")]
                pieces.append("<ul>")
                for item in items:
                    pieces.append("<li>%s</li>" % _render_text(item))
                pieces.append("</ul>")
            else:
                pieces.append('<p style="margin: 0 0 12px;">%s</p>' % _render_text(paragraph))
        pieces.append("</section>")
        return "\n".join(pieces)
