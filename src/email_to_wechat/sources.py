import json
import logging
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from typing import Iterable, List, Optional

from .models import SourceCandidate

LOGGER = logging.getLogger(__name__)


class SourceFetchError(RuntimeError):
    pass


class BaseSource:
    name = "source"

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        raise NotImplementedError


class HackerNewsSource(BaseSource):
    name = "hackernews"
    topstories_url = "https://hacker-news.firebaseio.com/v0/topstories.json"
    item_url = "https://hacker-news.firebaseio.com/v0/item/%s.json"

    def __init__(self, timeout: int = 8) -> None:
        self.timeout = timeout

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        LOGGER.info("fetching Hacker News top stories limit=%d timeout=%ss", limit, self.timeout)
        ids = _read_json(self.topstories_url, self.timeout)
        scan_limit = min(max(limit * 2, limit), 30)
        LOGGER.info("Hacker News returned %d story ids; scanning first %d", len(ids), scan_limit)
        candidates = []
        for item_id in ids[:scan_limit]:
            item = _read_json(self.item_url % item_id, self.timeout)
            if not isinstance(item, dict) or item.get("type") != "story":
                continue
            published_at = _from_unix(item.get("time"))
            if not _in_window(published_at, date_from, date_to):
                continue
            url = item.get("url") or ("https://news.ycombinator.com/item?id=%s" % item.get("id", item_id))
            hn_url = "https://news.ycombinator.com/item?id=%s" % item.get("id", item_id)
            score = int(item.get("score", 0) or 0)
            comments = int(item.get("descendants", 0) or 0)
            candidates.append(
                SourceCandidate(
                    source=self.name,
                    title=item.get("title", ""),
                    summary=(
                        "Hacker News 热门讨论：%s 分，%s 条评论。该条目代表开发者社区正在关注这个议题，"
                        "适合作为技术圈风向信号；需要结合原文或讨论判断事实细节。"
                    )
                    % (score, comments),
                    url=url,
                    published_at=published_at,
                    score=float(score),
                    metadata={
                        "hn_id": str(item.get("id", item_id)),
                        "hn_url": hn_url,
                        "comments": str(comments),
                    },
                )
            )
            if len(candidates) >= limit:
                break
        LOGGER.info("fetched %d candidates from Hacker News", len(candidates))
        return candidates


class ArxivSource(BaseSource):
    name = "arxiv"
    endpoint = "https://export.arxiv.org/api/query"

    def __init__(self, timeout: int = 8) -> None:
        self.timeout = timeout

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        LOGGER.info("fetching arXiv papers limit=%d timeout=%ss", limit, self.timeout)
        query = urllib.parse.urlencode(
            {
                "search_query": "cat:cs.AI OR cat:cs.CL OR cat:cs.LG OR cat:stat.ML",
                "sortBy": "submittedDate",
                "sortOrder": "descending",
                "max_results": str(limit * 2),
            }
        )
        root = _read_xml("%s?%s" % (self.endpoint, query), self.timeout)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        candidates = []
        for entry in root.findall("atom:entry", ns):
            title = _xml_text(entry.find("atom:title", ns))
            summary = " ".join(_xml_text(entry.find("atom:summary", ns)).split())
            published_at = _parse_datetime(_xml_text(entry.find("atom:published", ns)))
            if not _in_window(published_at, date_from, date_to):
                continue
            url = _xml_text(entry.find("atom:id", ns))
            candidates.append(
                SourceCandidate(
                    source=self.name,
                    title=title,
                    summary=("arXiv 论文摘要：%s" % summary)[:700],
                    url=url,
                    published_at=published_at,
                    score=20.0,
                    category_hint="ai",
                )
            )
            if len(candidates) >= limit:
                break
        LOGGER.info("fetched %d candidates from arXiv", len(candidates))
        return candidates


class GitHubSearchSource(BaseSource):
    name = "github"
    endpoint = "https://api.github.com/search/repositories"

    def __init__(self, timeout: int = 8) -> None:
        self.timeout = timeout

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        LOGGER.info("fetching GitHub repositories limit=%d timeout=%ss", limit, self.timeout)
        created = ">=%s" % (date_from.isoformat() if date_from else "2020-01-01")
        query = urllib.parse.urlencode(
            {
                "q": "created:%s stars:>20" % created,
                "sort": "stars",
                "order": "desc",
                "per_page": str(limit),
            }
        )
        data = _read_json("%s?%s" % (self.endpoint, query), self.timeout, headers={"Accept": "application/vnd.github+json"})
        candidates = []
        for item in data.get("items", []):
            published_at = _parse_datetime(item.get("created_at", ""))
            if not _in_window(published_at, date_from, date_to):
                continue
            stars = int(item.get("stargazers_count", 0) or 0)
            language = item.get("language") or "Unknown"
            description = item.get("description") or "No description."
            candidates.append(
                SourceCandidate(
                    source=self.name,
                    title=item.get("full_name") or item.get("name", ""),
                    summary="GitHub 新项目：%s；语言：%s；stars：%s。它可能代表开发者工具或开源生态的新动向。" % (
                        description,
                        language,
                        stars,
                    ),
                    url=item.get("html_url", ""),
                    published_at=published_at,
                    score=float(stars),
                    metadata={"language": language, "stars": str(stars)},
                )
            )
        LOGGER.info("fetched %d candidates from GitHub search", len(candidates))
        return candidates


class MultiSourceFetcher:
    def __init__(self, sources: Iterable[BaseSource] = None) -> None:
        self.sources = list(sources) if sources is not None else [
            HackerNewsSource(),
            ArxivSource(),
            GitHubSearchSource(),
        ]

    def fetch(self, date_from: Optional[date], date_to: Optional[date], limit_per_source: int = 20) -> List[SourceCandidate]:
        candidates = []
        for source in self.sources:
            try:
                LOGGER.info("starting source fetch source=%s", source.name)
                source_candidates = source.fetch(date_from=date_from, date_to=date_to, limit=limit_per_source)
                LOGGER.info("finished source fetch source=%s candidates=%d", source.name, len(source_candidates))
                candidates.extend(source_candidates)
            except SourceFetchError as exc:
                LOGGER.warning("source %s failed: %s", source.name, exc)
        LOGGER.info("fetched %d total candidates from %d sources", len(candidates), len(self.sources))
        return candidates


def _read_json(url: str, timeout: int, headers=None):
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, json.JSONDecodeError) as exc:
        raise SourceFetchError("%s: %s" % (url, exc)) from exc


def _read_xml(url: str, timeout: int):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return ET.fromstring(response.read())
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, ET.ParseError) as exc:
        raise SourceFetchError("%s: %s" % (url, exc)) from exc


def _from_unix(value) -> Optional[datetime]:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _parse_datetime(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _in_window(value: Optional[datetime], date_from: Optional[date], date_to: Optional[date]) -> bool:
    if value is None or not (date_from or date_to):
        return True
    value_date = value.date()
    if date_from and value_date < date_from:
        return False
    if date_to and value_date >= date_to:
        return False
    return True


def _xml_text(element) -> str:
    if element is None or element.text is None:
        return ""
    return element.text.strip()
