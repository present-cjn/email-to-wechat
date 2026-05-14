import re
from abc import ABC, abstractmethod
from typing import List, Tuple

from .cleaner import clean_text
from .html_utils import html_to_text
from .models import Article, ArticleItem, ArticleSection, MailMessage


class NewsletterParser(ABC):
    name = "base"

    @abstractmethod
    def can_parse(self, message: MailMessage) -> bool:
        raise NotImplementedError

    @abstractmethod
    def parse(self, message: MailMessage) -> Article:
        raise NotImplementedError


KNOWN_TLDR_HEADINGS = {
    "big tech & startups",
    "science & futuristic technology",
    "programming, design & data science",
    "miscellaneous",
    "quick links",
    "ai",
    "data",
    "devops",
    "design",
    "fintech",
    "founders",
    "infosec",
    "it",
    "marketing",
    "product",
    "sponsor",
    "sponsors",
}

URL_PATTERN = re.compile(r"https?://[^\s)>\]]+")


class TldrParser(NewsletterParser):
    name = "tldr"

    def can_parse(self, message: MailMessage) -> bool:
        haystack = "%s %s" % (message.sender.lower(), message.subject.lower())
        return "tldr" in haystack

    def parse(self, message: MailMessage) -> Article:
        source_text = html_to_text(message.html) if message.html else message.text
        text = clean_text(source_text)
        title = self._title_from_subject(message.subject)
        sections = self._sections_from_text(text)
        digest = self._digest(sections)
        return Article(
            title=title,
            source="tldr",
            date=message.date,
            digest=digest,
            sections=sections,
            original_message_id=message.stable_id(),
            metadata={"parser": self.name, "sender": message.sender},
        )

    @staticmethod
    def _title_from_subject(subject: str) -> str:
        cleaned = re.sub(r"^\s*tldr\s*[:|-]?\s*", "", subject, flags=re.IGNORECASE).strip()
        return cleaned or subject or "TLDR Newsletter"

    def _sections_from_text(self, text: str) -> List[ArticleSection]:
        sections: List[ArticleSection] = []
        current_title = "Highlights"
        current_lines: List[str] = []

        for line in text.splitlines():
            normalized = line.strip()
            if not normalized:
                if current_lines and current_lines[-1] != "":
                    current_lines.append("")
                continue
            if self._is_heading(normalized):
                self._append_section(sections, current_title, current_lines)
                current_title = normalized
                current_lines = []
            else:
                current_lines.append(normalized)

        self._append_section(sections, current_title, current_lines)
        if not sections and text.strip():
            sections.append(ArticleSection(title="Highlights", body=text.strip()))
        return sections

    @staticmethod
    def _append_section(sections: List[ArticleSection], title: str, lines: List[str]) -> None:
        body = "\n".join(lines).strip()
        if body:
            items = TldrParser._items_from_body(body)
            links = []
            for item in items:
                links.extend(item.links)
            sections.append(ArticleSection(title=title, body=body, links=links, items=items))

    @staticmethod
    def _items_from_body(body: str) -> List[ArticleItem]:
        raw_blocks = [block.strip() for block in re.split(r"\n\s*\n", body) if block.strip()]
        blocks: List[str] = []
        for block in raw_blocks:
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            if len(lines) > 1 and all(line.startswith(("- ", "* ")) for line in lines):
                blocks.extend(lines)
            else:
                blocks.append(block)
        items: List[ArticleItem] = []
        pending_title = ""

        for block in blocks:
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            if not lines:
                continue
            normalized = "\n".join(lines)
            if TldrParser._looks_like_item_title(normalized) and not URL_PATTERN.search(normalized):
                if pending_title:
                    items.append(ArticleItem(title=pending_title, summary="", links=[]))
                pending_title = normalized.lstrip("- ").strip()
                continue

            links = TldrParser._extract_links(normalized)
            summary = TldrParser._strip_links(normalized)
            summary = re.sub(r"^\s*[-*]\s*", "", summary).strip()
            if pending_title:
                title = pending_title
                pending_title = ""
            else:
                title, summary = TldrParser._split_title_summary(summary)
            if title or summary or links:
                items.append(ArticleItem(title=title or "资讯", summary=summary, links=links))

        if pending_title:
            items.append(ArticleItem(title=pending_title, summary="", links=[]))
        if not items and body.strip():
            links = TldrParser._extract_links(body)
            items.append(ArticleItem(title="资讯", summary=TldrParser._strip_links(body), links=links))
        return items

    @staticmethod
    def _extract_links(text: str) -> List[str]:
        links = []
        seen = set()
        for raw_link in URL_PATTERN.findall(text):
            link = raw_link.rstrip(".,;:")
            if link not in seen:
                links.append(link)
                seen.add(link)
        return links

    @staticmethod
    def _strip_links(text: str) -> str:
        text = URL_PATTERN.sub("", text)
        text = re.sub(r"\(\s*\)", "", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    @staticmethod
    def _split_title_summary(text: str) -> Tuple[str, str]:
        text = text.strip()
        if not text:
            return "资讯", ""
        if " - " in text:
            title, summary = text.split(" - ", 1)
            return title.strip(), summary.strip()
        if ": " in text and len(text.split(": ", 1)[0]) <= 80:
            title, summary = text.split(": ", 1)
            return title.strip(), summary.strip()
        sentences = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)
        if len(sentences) == 2 and len(sentences[0]) <= 100:
            return sentences[0].strip(), sentences[1].strip()
        if len(text) <= 120:
            return text, ""
        return "资讯", text

    @staticmethod
    def _looks_like_item_title(text: str) -> bool:
        if "\n" in text:
            return False
        text = text.strip().lstrip("- ").strip()
        if not text or len(text) > 120:
            return False
        if text.endswith((".", "。", "!", "！", "?", "？")):
            return False
        return True

    @staticmethod
    def _is_heading(line: str) -> bool:
        lowered = line.lower().strip(":")
        if lowered in KNOWN_TLDR_HEADINGS:
            return True
        if len(line) > 80:
            return False
        if " " not in line:
            return False
        if re.search(r"https?://", line):
            return False
        return bool(re.match(r"^[A-Z][A-Za-z0-9 &,/+-]+$", line)) and line.count(" ") <= 6

    @staticmethod
    def _digest(sections: List[ArticleSection]) -> str:
        for section in sections:
            body = re.sub(r"\s+", " ", section.body).strip()
            if body:
                return body[:120]
        return ""


class ParserRegistry:
    def __init__(self, parsers=None) -> None:
        self.parsers = parsers or [TldrParser()]

    def parser_for(self, message: MailMessage) -> NewsletterParser:
        for parser in self.parsers:
            if parser.can_parse(message):
                return parser
        return GenericParser()


class GenericParser(NewsletterParser):
    name = "generic"

    def can_parse(self, message: MailMessage) -> bool:
        return True

    def parse(self, message: MailMessage) -> Article:
        source_text = html_to_text(message.html) if message.html else message.text
        body = clean_text(source_text)
        return Article(
            title=message.subject or "Newsletter",
            source="generic",
            date=message.date,
            digest=re.sub(r"\s+", " ", body)[:120],
            sections=[ArticleSection(title="正文", body=body)] if body else [],
            original_message_id=message.stable_id(),
            metadata={"parser": self.name, "sender": message.sender},
        )
