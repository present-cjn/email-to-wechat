from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class MailMessage:
    uid: str
    message_id: str
    sender: str
    subject: str
    date: Optional[datetime]
    text: str
    html: str = ""

    def stable_id(self) -> str:
        return self.message_id or self.uid


@dataclass
class ArticleItem:
    title: str
    summary: str
    links: List[str] = field(default_factory=list)


@dataclass
class ArticleSection:
    title: str
    body: str
    links: List[str] = field(default_factory=list)
    items: List[ArticleItem] = field(default_factory=list)


@dataclass
class Article:
    title: str
    source: str
    date: Optional[datetime]
    digest: str
    sections: List[ArticleSection]
    original_message_id: str
    metadata: Dict[str, str] = field(default_factory=dict)


@dataclass
class BriefingItem:
    title: str
    summary: str
    significance: str
    category: str
    source_links: List[str] = field(default_factory=list)


@dataclass
class Briefing:
    title: str
    date: Optional[datetime]
    overview: str
    items: List[BriefingItem]
    source: str
    original_message_id: str
    metadata: Dict[str, str] = field(default_factory=dict)

    def to_article(self) -> Article:
        return Article(
            title=self.title,
            source=self.source,
            date=self.date,
            digest=self.overview,
            sections=[],
            original_message_id=self.original_message_id,
            metadata=dict(self.metadata, briefing="true"),
        )


@dataclass
class ColumnItem:
    title: str
    summary: str
    significance: str
    source_links: List[str] = field(default_factory=list)
    source_label: str = ""
    content_type: str = "news"
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ColumnSection:
    key: str
    title: str
    subtitle: str
    items: List[ColumnItem] = field(default_factory=list)
    commentary: str = ""


@dataclass
class ColumnDigest:
    title: str
    issue: str
    date: Optional[datetime]
    intro: str
    sections: List[ColumnSection]
    source: str
    original_message_id: str
    metadata: Dict[str, str] = field(default_factory=dict)

    def to_article(self) -> Article:
        return Article(
            title=self.title,
            source=self.source,
            date=self.date,
            digest=self.intro,
            sections=[],
            original_message_id=self.original_message_id,
            metadata=dict(self.metadata, column_digest="true"),
        )


@dataclass(frozen=True)
class SourceCandidate:
    source: str
    title: str
    summary: str = ""
    url: str = ""
    published_at: Optional[datetime] = None
    score: float = 0.0
    category_hint: str = ""
    metadata: Dict[str, str] = field(default_factory=dict)
    section_hint: str = ""
    topic_tags: List[str] = field(default_factory=list)
    freshness: float = 1.0
    evergreen: bool = False
    source_quality: float = 1.0
    selection_reason: str = ""
    content_type: str = "news"

    def stable_key(self) -> str:
        if self.metadata.get("stable_key"):
            return self.metadata["stable_key"]
        return self.url or "%s:%s" % (self.source, self.title)


@dataclass(frozen=True)
class ProcessResult:
    message_id: str
    subject: str
    status: str
    detail: str = ""

    def summary(self) -> str:
        if self.detail:
            return "%s %s - %s" % (self.status, self.subject, self.detail)
        return "%s %s" % (self.status, self.subject)
