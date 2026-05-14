import re
from abc import ABC, abstractmethod
from typing import List

from .cleaner import clean_text
from .html_utils import html_to_text
from .models import Article, ArticleSection, MailMessage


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
    "sponsor",
    "sponsors",
}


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
            links = re.findall(r"https?://\S+", body)
            sections.append(ArticleSection(title=title, body=body, links=links))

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
