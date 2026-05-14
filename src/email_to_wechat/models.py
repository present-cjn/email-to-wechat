from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional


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
