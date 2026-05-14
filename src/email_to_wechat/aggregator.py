import logging
import re
from datetime import date, datetime, time
from typing import Callable, Dict, Iterable, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .briefing import NOISE_PATTERN
from .column_digest import AI_PATTERN, MONEY_PATTERN, MONEY_STRONG_PATTERN
from .models import SourceCandidate

LOGGER = logging.getLogger(__name__)


class CandidateAggregator:
    def __init__(self, is_used_url: Optional[Callable[[str], bool]] = None) -> None:
        self.is_used_url = is_used_url or (lambda url: False)

    def aggregate(
        self,
        candidates: Iterable[SourceCandidate],
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        max_candidates: int = 36,
        include_used: bool = False,
    ) -> List[SourceCandidate]:
        filtered = []
        seen_urls = set()
        seen_titles = set()
        total = 0
        for candidate in candidates:
            total += 1
            if not self._in_window(candidate, date_from, date_to):
                continue
            if not self._is_useful(candidate):
                continue
            normalized_url = normalize_url(candidate.url)
            if normalized_url:
                if normalized_url in seen_urls:
                    continue
                if not include_used and self.is_used_url(normalized_url):
                    continue
                seen_urls.add(normalized_url)
            title_key = normalize_title(candidate.title)
            if title_key and title_key in seen_titles:
                continue
            seen_titles.add(title_key)
            filtered.append(self._with_bucket(candidate))

        ranked = sorted(filtered, key=self._rank_key, reverse=True)
        selected = ranked[:max_candidates]
        LOGGER.info(
            "aggregated source candidates total=%d useful=%d selected=%d ai=%d money=%d other=%d",
            total,
            len(filtered),
            len(selected),
            sum(1 for item in selected if item.category_hint == "ai"),
            sum(1 for item in selected if item.category_hint == "money"),
            sum(1 for item in selected if item.category_hint == "other"),
        )
        return selected

    @staticmethod
    def _in_window(candidate: SourceCandidate, date_from: Optional[date], date_to: Optional[date]) -> bool:
        if not candidate.published_at or not (date_from or date_to):
            return True
        published = candidate.published_at
        if isinstance(published, datetime):
            published_date = published.date()
        else:
            published_date = published
        if date_from and published_date < date_from:
            return False
        if date_to and published_date >= date_to:
            return False
        return True

    @staticmethod
    def _is_useful(candidate: SourceCandidate) -> bool:
        text = "%s %s" % (candidate.title, candidate.summary)
        return bool(candidate.title.strip()) and not NOISE_PATTERN.search(text)

    @staticmethod
    def _with_bucket(candidate: SourceCandidate) -> SourceCandidate:
        if candidate.category_hint:
            return candidate
        text = "%s %s" % (candidate.title, candidate.summary)
        bucket = "other"
        if MONEY_STRONG_PATTERN.search(text):
            bucket = "money"
        elif AI_PATTERN.search(text):
            bucket = "ai"
        elif MONEY_PATTERN.search(text):
            bucket = "money"
        metadata = dict(candidate.metadata)
        metadata["normalized_url"] = normalize_url(candidate.url)
        return SourceCandidate(
            source=candidate.source,
            title=candidate.title,
            summary=candidate.summary,
            url=candidate.url,
            published_at=candidate.published_at,
            score=candidate.score,
            category_hint=bucket,
            metadata=metadata,
        )

    @staticmethod
    def _rank_key(candidate: SourceCandidate):
        bucket_bonus = {"ai": 3.0, "money": 2.0, "other": 0.0}.get(candidate.category_hint, 0.0)
        source_bonus = {"hackernews": 2.0, "arxiv": 1.5, "github": 1.0, "tldr": 0.3}.get(
            candidate.source.lower(),
            0.0,
        )
        timestamp = 0.0
        if candidate.published_at:
            timestamp = datetime.combine(candidate.published_at.date(), time()).timestamp()
        return candidate.score + bucket_bonus + source_bonus, timestamp


def normalize_url(url: str) -> str:
    if not url:
        return ""
    split = urlsplit(url.strip())
    query = [
        (key, value)
        for key, value in parse_qsl(split.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in {"ref", "ref_src"}
    ]
    path = split.path.rstrip("/") or split.path
    return urlunsplit((split.scheme.lower(), split.netloc.lower(), path, urlencode(query), ""))


def normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", title.lower()).strip()


def candidates_to_model_payload(candidates: List[SourceCandidate]) -> List[Dict[str, object]]:
    payload = []
    for candidate in candidates:
        payload.append(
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
    return payload
