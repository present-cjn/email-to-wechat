import json
import logging
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from typing import Iterable, List, Optional

from .config import SourceConfig
from .models import SourceCandidate

LOGGER = logging.getLogger(__name__)

AI_KEYWORDS = (
    "ai",
    "artificial intelligence",
    "llm",
    "openai",
    "anthropic",
    "claude",
    "gemini",
    "agent",
    "model",
    "inference",
    "gpu",
    "nvidia",
    "hugging face",
    "machine learning",
)

MONEY_TOPIC_RULES = (
    ("macro", ("fed", "federal reserve", "rate", "rates", "inflation", "cpi", "ppi", "jobs", "employment", "payroll", "gdp", "pmi", "central bank", "treasury", "yield", "bond", "bonds", "recession", "tariff")),
    ("market_news", ("stocks", "stock market", "nasdaq", "s&p", "dow", "gold", "oil", "dollar", "yen", "yuan", "market", "markets", "equities", "commodities", "volatility")),
    ("company_finance", ("funding", "raises", "raised", "ipo", "acquisition", "acquires", "merger", "earnings", "revenue", "profit", "valuation", "layoffs", "bankruptcy", "buyback", "capex")),
    ("web3", ("bitcoin", "btc", "ethereum", "eth", "crypto", "stablecoin", "token", "defi", "coinbase", "binance", "etf")),
)

AI_BUSINESS_MONEY_TERMS = (
    "funding",
    "raises",
    "raised",
    "ipo",
    "acquisition",
    "acquires",
    "merger",
    "earnings",
    "revenue",
    "profit",
    "valuation",
    "pricing",
    "subscription",
    "enterprise",
    "capex",
    "datacenter",
    "data center",
    "chip",
    "gpu",
    "semiconductor",
)

DEFAULT_KNOWLEDGE_BASE_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "data", "knowledge_cards.json")
)

FALLBACK_KNOWLEDGE_CARDS = (
    {
        "key": "money:nasdaq-risk-temperature",
        "section": "money",
        "title": "纳指为什么常被当成科技风险偏好的温度计？",
        "summary": "纳斯达克指数权重集中在大型科技和成长股，利率预期、AI 资本开支、企业盈利和风险偏好都会影响它。观察纳指不是为了猜短线，而是理解市场愿意为未来增长付多少钱。",
        "tags": ["market", "nasdaq", "valuation"],
    },
    {
        "key": "money:gold-portfolio-role",
        "section": "money",
        "title": "黄金在资产配置里通常代表什么？",
        "summary": "黄金不产生现金流，但常被视为实际利率、美元信用、地缘风险和避险需求的综合镜子。它适合放在宏观语境里看，而不是只看一天涨跌。",
        "tags": ["gold", "macro", "risk"],
    },
    {
        "key": "money:yield-curve",
        "section": "money",
        "title": "什么是收益率曲线？",
        "summary": "收益率曲线描述不同期限国债利率。短端更受央行政策影响，长端更反映增长和通胀预期；倒挂常被用来观察经济放缓风险。",
        "tags": ["rates", "macro", "economics"],
    },
    {
        "key": "ai:agent-hard-parts",
        "section": "ai",
        "title": "AI Agent 的核心难点不只是会调用工具",
        "summary": "Agent 真正困难的是目标拆解、状态管理、错误恢复、权限边界和成本控制。能跑 demo 不等于能在企业流程里稳定创造价值。",
        "tags": ["agent", "product", "startup"],
    },
)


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
                    category_hint="ai" if _contains_any(item.get("title", ""), AI_KEYWORDS) else "",
                    section_hint="ai" if _contains_any(item.get("title", ""), AI_KEYWORDS) else "",
                    topic_tags=["community", "hackernews"],
                    source_quality=1.1,
                )
            )
            if len(candidates) >= limit:
                break
        LOGGER.info("fetched %d candidates from Hacker News", len(candidates))
        return candidates


class HackerNewsAISource(HackerNewsSource):
    name = "hackernews_ai"

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        candidates = super().fetch(date_from=date_from, date_to=date_to, limit=max(limit * 2, limit))
        filtered = [
            candidate
            for candidate in candidates
            if _contains_any("%s %s" % (candidate.title, candidate.summary), AI_KEYWORDS)
        ][:limit]
        LOGGER.info("filtered %d AI candidates from Hacker News", len(filtered))
        return filtered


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
                    section_hint="ai",
                    topic_tags=["research", "paper"],
                    source_quality=0.9,
                )
            )
            if len(candidates) >= limit:
                break
        LOGGER.info("fetched %d candidates from arXiv", len(candidates))
        return candidates


class GitHubSearchSource(BaseSource):
    name = "github_ai"
    endpoint = "https://api.github.com/search/repositories"

    def __init__(self, timeout: int = 8) -> None:
        self.timeout = timeout

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        LOGGER.info("fetching GitHub repositories limit=%d timeout=%ss", limit, self.timeout)
        created = ">=%s" % (date_from.isoformat() if date_from else "2020-01-01")
        query = urllib.parse.urlencode(
            {
                "q": "created:%s stars:>20 ai OR llm OR agent OR openai OR claude OR inference" % created,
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
                    category_hint="ai",
                    section_hint="ai",
                    topic_tags=["github", "developer-tools", "startup"],
                    source_quality=0.7,
                )
            )
        LOGGER.info("fetched %d candidates from GitHub search", len(candidates))
        return candidates


class MarketSnapshotSource(BaseSource):
    name = "money_market"
    stooq_url = "https://stooq.com/q/l/?s=%s&f=sd2t2ohlcv&h&e=csv"
    coingecko_url = "https://api.coingecko.com/api/v3/simple/price?ids=%s&vs_currencies=usd&include_24hr_change=true"

    def __init__(self, symbols: Optional[List[str]] = None, coingecko_ids: Optional[List[str]] = None, timeout: int = 8) -> None:
        self.symbols = symbols or ["qqq.us", "spy.us", "smh.us", "gld.us", "uso.us", "ashr.us", "kweb.us", "uup.us"]
        self.coingecko_ids = coingecko_ids or ["bitcoin", "ethereum"]
        self.timeout = timeout

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        candidates: List[SourceCandidate] = []
        for symbol in self.symbols:
            try:
                candidate = self._fetch_stooq(symbol)
                if candidate:
                    candidates.append(candidate)
            except SourceFetchError as exc:
                LOGGER.warning("market symbol %s failed: %s", symbol, exc)
        candidates.extend(self._fetch_coingecko())
        LOGGER.info("fetched %d market snapshot candidates", len(candidates))
        return candidates[:limit]

    def _fetch_stooq(self, symbol: str) -> Optional[SourceCandidate]:
        rows = _read_text(self.stooq_url % urllib.parse.quote(symbol), self.timeout).strip().splitlines()
        if len(rows) < 2:
            return None
        headers = [item.strip().lower() for item in rows[0].split(",")]
        values = [item.strip() for item in rows[1].split(",")]
        data = dict(zip(headers, values))
        close = data.get("close", "N/D")
        open_value = data.get("open", "N/D")
        if close == "N/D":
            return None
        label = _market_label(symbol)
        change_text = _change_text(open_value, close)
        return SourceCandidate(
            source=self.name,
            title="%s 市场快照" % label,
            summary="%s 最新价格约为 %s。%s 这类数据适合用作长期市场温度计，不构成投资建议。" % (label, close, change_text),
            url="https://stooq.com/q/?s=%s" % urllib.parse.quote(symbol),
            published_at=datetime.now(timezone.utc),
            score=30.0,
            category_hint="money",
            section_hint="money",
            metadata={
                "symbol": symbol,
                "symbol_or_coin": symbol,
                "label": label,
                "price": close,
                "close": close,
                "open": open_value,
                "change_text": change_text,
            },
            topic_tags=["market", label],
            source_quality=1.0,
            content_type="market_snapshot",
        )

    def _fetch_coingecko(self) -> List[SourceCandidate]:
        if not self.coingecko_ids:
            return []
        url = self.coingecko_url % urllib.parse.quote(",".join(self.coingecko_ids))
        try:
            data = _read_json(url, self.timeout)
        except SourceFetchError as exc:
            LOGGER.warning("CoinGecko failed: %s", exc)
            return []
        candidates = []
        for coin_id, values in data.items():
            price = values.get("usd")
            change = values.get("usd_24h_change")
            if price is None:
                continue
            candidates.append(
                SourceCandidate(
                    source="coingecko",
                    title="%s 加密市场快照" % coin_id.upper(),
                    summary="%s 最新美元价格约为 %s，24 小时变化约为 %.2f%%。这适合作为 Web3 风险偏好的背景信号。" % (
                        coin_id.upper(),
                        price,
                        float(change or 0.0),
                    ),
                    url="https://www.coingecko.com/en/coins/%s" % coin_id,
                    published_at=datetime.now(timezone.utc),
                    score=28.0,
                    category_hint="money",
                    section_hint="money",
                    metadata={
                        "coin_id": coin_id,
                        "symbol_or_coin": coin_id,
                        "label": coin_id.upper(),
                        "price": str(price),
                        "price_usd": str(price),
                        "change_24h": str(change),
                        "change_text": "24 小时变化约为 %.2f%%。" % float(change or 0.0),
                    },
                    topic_tags=["crypto", "web3", "market"],
                    source_quality=1.0,
                    content_type="market_snapshot",
                )
            )
        return candidates


class KnowledgeCardSource(BaseSource):
    name = "knowledge_cards"

    def __init__(self, path: str = None) -> None:
        self.path = path or DEFAULT_KNOWLEDGE_BASE_PATH

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        candidates = []
        cards = self._load_cards()
        for card in cards[:limit]:
            section = card["section"]
            stable_id = card.get("id") or card.get("key") or _knowledge_card_key(card)
            metadata = {
                "stable_key": "knowledge:%s" % stable_id,
                "knowledge_id": stable_id,
                "source_type": card.get("source_type", ""),
                "source_title": card.get("source_title", ""),
                "author_or_creator": card.get("author_or_creator", ""),
                "source_year": str(card.get("source_year", "")),
            }
            summary = _knowledge_card_summary(card)
            candidates.append(
                SourceCandidate(
                    source=self.name,
                    title=card["title"],
                    summary=summary,
                    url="",
                    published_at=None,
                    score=float(card.get("weight", 8.0)),
                    category_hint=section,
                    section_hint=section,
                    topic_tags=card.get("tags", []),
                    evergreen=True,
                    source_quality=0.8,
                    metadata=metadata,
                    content_type="knowledge",
                )
            )
        return candidates

    def _load_cards(self) -> List[dict]:
        if not os.path.exists(self.path):
            LOGGER.warning("knowledge base file missing path=%s; using fallback cards", self.path)
            return list(FALLBACK_KNOWLEDGE_CARDS)
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            LOGGER.warning("knowledge base file unreadable path=%s error=%s; using fallback cards", self.path, exc)
            return list(FALLBACK_KNOWLEDGE_CARDS)
        if not isinstance(data, list):
            LOGGER.warning("knowledge base file must contain a JSON list path=%s; using fallback cards", self.path)
            return list(FALLBACK_KNOWLEDGE_CARDS)
        cards = [card for card in data if _valid_knowledge_card(card)]
        if len(cards) < len(data):
            LOGGER.warning("knowledge base skipped invalid cards path=%s skipped=%d", self.path, len(data) - len(cards))
        return cards or list(FALLBACK_KNOWLEDGE_CARDS)


class RSSSource(BaseSource):
    def __init__(self, name: str, urls: List[str], section_hint: str, category_hint: str, topic_tags: List[str], timeout: int = 8) -> None:
        self.name = name
        self.urls = urls
        self.section_hint = section_hint
        self.category_hint = category_hint
        self.topic_tags = topic_tags
        self.timeout = timeout

    def fetch(self, date_from: Optional[date] = None, date_to: Optional[date] = None, limit: int = 20) -> List[SourceCandidate]:
        candidates = []
        for url in self.urls:
            try:
                candidates.extend(self._fetch_feed(url, date_from, date_to, limit))
            except SourceFetchError as exc:
                LOGGER.warning("RSS source %s failed: %s", url, exc)
        return candidates[:limit]

    def _fetch_feed(self, url: str, date_from: Optional[date], date_to: Optional[date], limit: int) -> List[SourceCandidate]:
        root = _read_xml(url, self.timeout)
        candidates = []
        entries = root.findall("{http://www.w3.org/2005/Atom}entry") or root.findall(".//item")
        for entry in entries:
            title = _first_xml_text(entry, ("{http://www.w3.org/2005/Atom}title", "title"))
            link = _entry_link(entry)
            summary = _first_xml_text(entry, ("{http://www.w3.org/2005/Atom}summary", "{http://www.w3.org/2005/Atom}content", "description"))
            published = _parse_datetime(_first_xml_text(entry, ("{http://www.w3.org/2005/Atom}updated", "{http://www.w3.org/2005/Atom}published", "pubDate")))
            if not _in_window(published, date_from, date_to):
                continue
            topic_tags = self._topic_tags(title, summary)
            candidates.append(
                SourceCandidate(
                    source=self.name,
                    title=title,
                    summary=("RSS 摘要：%s" % " ".join(summary.split()))[:700],
                    url=link or url,
                    published_at=published,
                    score=35.0,
                    category_hint=self.category_hint,
                    section_hint=self.section_hint,
                    topic_tags=topic_tags,
                    source_quality=1.2,
                    content_type="news",
                )
            )
            if len(candidates) >= limit:
                break
        LOGGER.info("fetched %d candidates from RSS source=%s", len(candidates), self.name)
        return candidates

    def _topic_tags(self, title: str, summary: str) -> List[str]:
        tags = list(self.topic_tags)
        if self.category_hint == "money":
            tags.extend(classify_money_topics("%s %s" % (title, summary)) or ["money-general"])
        return _dedupe(tags)


class MultiSourceFetcher:
    def __init__(self, sources: Iterable[BaseSource] = None, config: SourceConfig = None) -> None:
        self.config = config or SourceConfig()
        self.sources = list(sources) if sources is not None else self._default_sources()

    def _default_sources(self) -> List[BaseSource]:
        sources: List[BaseSource] = [
            HackerNewsAISource(),
            ArxivSource(),
            GitHubSearchSource(),
            MarketSnapshotSource(self.config.market_symbols, self.config.coingecko_ids),
            KnowledgeCardSource(),
        ]
        if self.config.ai_rss_urls:
            sources.append(RSSSource("ai_news", self.config.ai_rss_urls, "ai", "ai", ["ai-news", "company"]))
        if self.config.money_rss_urls:
            sources.append(RSSSource("money_news", self.config.money_rss_urls, "money", "money", ["money-news"]))
        return sources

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


def _read_text(url: str, timeout: int) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "email-to-wechat/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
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


def _contains_any(text: str, needles) -> bool:
    lowered = (text or "").lower()
    for needle in needles:
        if needle == "ai":
            if any(token == "ai" for token in re.split(r"[^a-z0-9]+", lowered)):
                return True
            continue
        if needle in lowered:
            return True
    return False


def _valid_knowledge_card(card) -> bool:
    if not isinstance(card, dict):
        return False
    for key in ("section", "title", "summary"):
        if not str(card.get(key, "")).strip():
            return False
    return card.get("section") in {"ai", "money", "other", "carbon"}


def _knowledge_card_key(card: dict) -> str:
    return "%s:%s" % (card.get("section", "other"), re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", card.get("title", "").lower()).strip("-"))


def _knowledge_card_summary(card: dict) -> str:
    parts = [str(card.get("summary", "")).strip()]
    quote = str(card.get("quote", "")).strip()
    if quote:
        parts.append("参考短句：%s" % quote)
    note = str(card.get("note", "")).strip()
    if note:
        parts.append("使用提示：%s" % note)
    source_title = str(card.get("source_title", "")).strip()
    if source_title:
        author = str(card.get("author_or_creator", "")).strip()
        year = str(card.get("source_year", "")).strip()
        source_bits = [bit for bit in (source_title, author, year) if bit]
        parts.append("出处：%s" % "，".join(source_bits))
    return " ".join(part for part in parts if part)


def _market_label(symbol: str) -> str:
    labels = {
        "qqq.us": "纳指100ETF(QQQ)",
        "spy.us": "标普500ETF(SPY)",
        "smh.us": "半导体ETF(SMH)",
        "gld.us": "黄金ETF(GLD)",
        "uso.us": "原油ETF(USO)",
        "ashr.us": "A股ETF(ASHR)",
        "kweb.us": "中概互联网ETF(KWEB)",
        "uup.us": "美元指数ETF(UUP)",
    }
    return labels.get(symbol.lower(), symbol.upper())


def classify_money_topics(text: str) -> List[str]:
    lowered = (text or "").lower()
    tags = []
    for tag, needles in MONEY_TOPIC_RULES:
        if any(needle in lowered for needle in needles):
            tags.append(tag)
    return tags


def is_ai_business_money(text: str) -> bool:
    lowered = (text or "").lower()
    return _contains_any(lowered, AI_KEYWORDS) and any(term in lowered for term in AI_BUSINESS_MONEY_TERMS)


def _dedupe(values: List[str]) -> List[str]:
    result = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _change_text(open_value: str, close: str) -> str:
    try:
        open_float = float(open_value)
        close_float = float(close)
    except (TypeError, ValueError):
        return "暂无法计算日内变化。"
    if open_float == 0:
        return "暂无法计算日内变化。"
    change = (close_float - open_float) / open_float * 100
    return "相对开盘约变化 %.2f%%。" % change


def _first_xml_text(entry, names) -> str:
    for name in names:
        value = _xml_text(entry.find(name))
        if value:
            return value
    return ""


def _entry_link(entry) -> str:
    atom_link = entry.find("{http://www.w3.org/2005/Atom}link")
    if atom_link is not None and atom_link.get("href"):
        return atom_link.get("href")
    return _xml_text(entry.find("link"))
