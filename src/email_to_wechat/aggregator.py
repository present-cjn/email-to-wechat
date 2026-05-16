import logging
import re
from datetime import date, datetime, time
from typing import Callable, Dict, Iterable, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .briefing import NOISE_PATTERN
from .column_digest import AI_PATTERN, MONEY_PATTERN, MONEY_STRONG_PATTERN
from .models import SourceCandidate
from .sources import classify_money_topics, is_ai_business_money

LOGGER = logging.getLogger(__name__)


class CandidateAggregator:
    def __init__(
        self,
        is_used_url: Optional[Callable[[str], bool]] = None,
        is_used_key: Optional[Callable[[str, Optional[int]], bool]] = None,
        section_quotas: Optional[Dict[str, int]] = None,
        knowledge_cooldown_days: int = 30,
    ) -> None:
        self.is_used_url = is_used_url or (lambda url: False)
        self.is_used_key = is_used_key or (lambda stable_key, cooldown_days=None: False)
        self.section_quotas = section_quotas or {"ai": 8, "money": 8, "other": 4}
        self.knowledge_cooldown_days = knowledge_cooldown_days
        self.last_dedupe_report = []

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
        seen_keys = set()
        self.last_dedupe_report = []
        total = 0
        for candidate in candidates:
            total += 1
            if not self._in_window(candidate, date_from, date_to):
                self._report(candidate, "outside_window")
                continue
            if not self._is_useful(candidate):
                self._report(candidate, "noise_or_empty")
                continue
            normalized_url = normalize_url(candidate.url)
            stable_key = self._stable_key(candidate, normalized_url)
            if candidate.content_type != "market_snapshot" and normalized_url:
                if normalized_url in seen_urls:
                    self._report(candidate, "duplicate_url_in_run", normalized_url)
                    continue
                if not include_used and self.is_used_url(normalized_url):
                    self._report(candidate, "used_url", normalized_url)
                    continue
                seen_urls.add(normalized_url)
            if candidate.content_type != "market_snapshot" and stable_key:
                cooldown_days = self.knowledge_cooldown_days if candidate.evergreen or candidate.content_type == "knowledge" else None
                if stable_key in seen_keys:
                    self._report(candidate, "duplicate_key_in_run", stable_key)
                    continue
                if not include_used and self.is_used_key(stable_key, cooldown_days):
                    self._report(candidate, "used_key", stable_key)
                    continue
                seen_keys.add(stable_key)
            title_key = normalize_title(candidate.title)
            if candidate.content_type != "market_snapshot" and title_key and title_key in seen_titles:
                self._report(candidate, "duplicate_title_in_run", title_key)
                continue
            seen_titles.add(title_key)
            filtered.append(self._with_bucket(candidate))

        selected = self._select_by_section(filtered, max_candidates)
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

    def _report(self, candidate: SourceCandidate, reason: str, key: str = "") -> None:
        self.last_dedupe_report.append(
            {
                "source": candidate.source,
                "title": candidate.title,
                "url": candidate.url,
                "stable_key": key or candidate.stable_key(),
                "content_type": candidate.content_type,
                "reason": reason,
            }
        )

    def _select_by_section(self, candidates: List[SourceCandidate], max_candidates: int) -> List[SourceCandidate]:
        groups: Dict[str, List[SourceCandidate]] = {"ai": [], "money": [], "other": []}
        for candidate in candidates:
            groups.setdefault(self._section_for(candidate), []).append(candidate)
        for key in list(groups):
            groups[key] = sorted(groups[key], key=self._rank_key, reverse=True)

        selected: List[SourceCandidate] = []
        seen = set()
        suppressed = set()
        for section in ("ai", "money", "other"):
            quota = self.section_quotas.get(section, 0)
            section_candidates = groups.get(section, [])
            if section == "money":
                primary = [candidate for candidate in section_candidates if candidate.content_type not in {"market_snapshot", "knowledge"}]
                market_context = [candidate for candidate in section_candidates if candidate.content_type == "market_snapshot"]
                market_context = sorted(market_context, key=_market_priority)
                knowledge_context = [candidate for candidate in section_candidates if candidate.content_type == "knowledge" or candidate.evergreen]
                money_news = [candidate for candidate in primary if self._is_true_money_candidate(candidate)]
                for candidate in primary:
                    if candidate not in money_news:
                        suppressed.add(candidate.stable_key())
                if not money_news and knowledge_context:
                    money_news = knowledge_context[:1]
                section_candidates = market_context[:8] + money_news[:quota]
            else:
                section_candidates = section_candidates[:quota]
            for candidate in section_candidates:
                selected.append(self._with_selection_reason(candidate, section))
                seen.add(candidate.stable_key())
                if len(selected) >= max_candidates:
                    return selected

        leftovers = []
        for candidates_for_section in groups.values():
            for candidate in candidates_for_section:
                if candidate.stable_key() not in seen and candidate.stable_key() not in suppressed:
                    leftovers.append(candidate)
        for candidate in sorted(leftovers, key=self._rank_key, reverse=True):
            selected.append(self._with_selection_reason(candidate, self._section_for(candidate)))
            if len(selected) >= max_candidates:
                break
        return selected

    @staticmethod
    def _in_window(candidate: SourceCandidate, date_from: Optional[date], date_to: Optional[date]) -> bool:
        if candidate.content_type in {"knowledge", "market_snapshot"} or candidate.evergreen:
            return True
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
            if candidate.section_hint == "money":
                return _copy_candidate(candidate, topic_tags=_money_topic_tags(candidate))
            if candidate.section_hint:
                return candidate
            return _copy_candidate(candidate, section_hint=candidate.category_hint)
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
        topic_tags = _money_topic_tags(candidate) if bucket == "money" else candidate.topic_tags
        return _copy_candidate(candidate, category_hint=bucket, section_hint=bucket, topic_tags=topic_tags, metadata=metadata)

    @staticmethod
    def _section_for(candidate: SourceCandidate) -> str:
        section = candidate.section_hint or candidate.category_hint or "other"
        return section if section in {"ai", "money", "other"} else "other"

    @staticmethod
    def _with_selection_reason(candidate: SourceCandidate, section: str) -> SourceCandidate:
        if candidate.selection_reason:
            return candidate
        return _copy_candidate(
            candidate,
            selection_reason="selected for %s by score %.2f from %s" % (section, candidate.score, candidate.source),
        )

    @staticmethod
    def _stable_key(candidate: SourceCandidate, normalized_url: str) -> str:
        if candidate.metadata.get("stable_key"):
            return candidate.metadata["stable_key"]
        if normalized_url:
            return normalized_url
        return "%s:%s" % (candidate.source, normalize_title(candidate.title))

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
        quality = candidate.source_quality or 1.0
        freshness = candidate.freshness if candidate.freshness is not None else 1.0
        evergreen_penalty = -2.0 if candidate.evergreen else 0.0
        return (candidate.score * quality * freshness) + bucket_bonus + source_bonus + evergreen_penalty, timestamp

    @staticmethod
    def _is_true_money_candidate(candidate: SourceCandidate) -> bool:
        if candidate.content_type == "market_snapshot":
            return True
        tags = set(candidate.topic_tags)
        true_money_tags = {"macro", "market_news", "company_finance", "web3", "money_knowledge", "money-news"}
        if tags.intersection(true_money_tags):
            return True
        text = "%s %s" % (candidate.title, candidate.summary)
        if candidate.source == "github_ai" and not is_ai_business_money(text):
            return False
        if AI_PATTERN.search(text) and not is_ai_business_money(text):
            return False
        return bool(classify_money_topics(text))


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


def _money_topic_tags(candidate: SourceCandidate) -> List[str]:
    tags = list(candidate.topic_tags)
    if candidate.content_type == "knowledge" or candidate.evergreen:
        tags.append("money_knowledge")
    tags.extend(classify_money_topics("%s %s" % (candidate.title, candidate.summary)))
    result = []
    for tag in tags:
        if tag and tag not in result:
            result.append(tag)
    return result


def _market_priority(candidate: SourceCandidate):
    value = " ".join(
        str(part or "").lower()
        for part in (
            candidate.metadata.get("symbol_or_coin"),
            candidate.metadata.get("symbol"),
            candidate.metadata.get("coin_id"),
            candidate.metadata.get("label"),
            candidate.title,
        )
    )
    priorities = (
        ("qqq", 0),
        ("spy", 1),
        ("smh", 2),
        ("gld", 3),
        ("ashr", 4),
        ("bitcoin", 5),
        ("btc", 5),
        ("uso", 6),
        ("kweb", 7),
        ("uup", 8),
        ("ethereum", 9),
        ("eth", 9),
    )
    for token, priority in priorities:
        if token in value:
            return priority
    return 99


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
                "section_hint": candidate.section_hint,
                "topic_tags": candidate.topic_tags,
                "evergreen": candidate.evergreen,
                "selection_reason": candidate.selection_reason,
                "content_type": candidate.content_type,
            }
        )
    return payload


def _copy_candidate(candidate: SourceCandidate, **updates) -> SourceCandidate:
    values = {
        "source": candidate.source,
        "title": candidate.title,
        "summary": candidate.summary,
        "url": candidate.url,
        "published_at": candidate.published_at,
        "score": candidate.score,
        "category_hint": candidate.category_hint,
        "metadata": candidate.metadata,
        "section_hint": candidate.section_hint,
        "topic_tags": candidate.topic_tags,
        "freshness": candidate.freshness,
        "evergreen": candidate.evergreen,
        "source_quality": candidate.source_quality,
        "selection_reason": candidate.selection_reason,
        "content_type": candidate.content_type,
    }
    values.update(updates)
    return SourceCandidate(**values)
