import json
import logging
import re
import socket
import urllib.error
import urllib.request
from datetime import date, datetime, time
from html import escape
from typing import Any, Dict, List

from .briefing import NOISE_PATTERN, _dedupe_links, _strip_json_fence
from .config import OpenAIConfig
from .models import Article, ArticleItem, ColumnDigest, ColumnItem, ColumnSection, SourceCandidate
from .translator import TranslationError

LOGGER = logging.getLogger(__name__)

AI_PATTERN = re.compile(
    r"\b(ai|artificial intelligence|llm|gpt|openai|anthropic|claude|gemini|qwen|model|agent|"
    r"robot|inference|gpu|nvidia|hugging face|machine learning|deep learning)\b",
    re.IGNORECASE,
)
MONEY_PATTERN = re.compile(
    r"\b(web3|crypto|bitcoin|btc|ethereum|eth|stablecoin|token|defi|coinbase|funding|valuation|"
    r"acquisition|ipo|revenue|profit|market|stock|fintech|stripe|bank|payment|pricing|subscription|"
    r"commercialization|enterprise|chip|semiconductor|datacenter|data center)\b",
    re.IGNORECASE,
)
MONEY_STRONG_PATTERN = re.compile(
    r"\b(web3|crypto|bitcoin|btc|ethereum|eth|stablecoin|token|defi|coinbase|funding|valuation|"
    r"acquisition|ipo|revenue|profit|stock|fintech|stripe|bank|payment|pricing|subscription|"
    r"commercialization|enterprise|chip|semiconductor|datacenter|data center)\b",
    re.IGNORECASE,
)


class ColumnDigestGenerator:
    def __init__(self, config: OpenAIConfig, timeout: int = 90) -> None:
        self.config = config
        self.timeout = timeout
        self.last_model_payload = None
        self.last_http_response_raw = ""
        self.last_model_content = ""
        self.last_model_json = None
        self.last_error = ""

    def generate(self, article: Article) -> ColumnDigest:
        self._reset_trace()
        candidates = self._candidate_items(article)
        LOGGER.info(
            "column digest candidates after filtering=%d ai=%d money=%d other=%d",
            len(candidates),
            sum(1 for item in candidates if item["bucket"] == "ai"),
            sum(1 for item in candidates if item["bucket"] == "money"),
            sum(1 for item in candidates if item["bucket"] == "other"),
        )
        if self.config.translation_enabled and self.config.api_key and candidates:
            try:
                return self._generate_with_model(article, candidates)
            except TranslationError as exc:
                self.last_error = str(exc)
                LOGGER.warning("column digest generation failed: %s; using deterministic fallback", exc)
        return self._fallback_digest(article, candidates)

    def generate_from_sources(
        self,
        candidates: List[SourceCandidate],
        issue: str,
        date_from: date,
        date_to: date,
    ) -> ColumnDigest:
        self._reset_trace()
        article = Article(
            title="AI、金钱与碳基生物｜%s" % issue,
            source="multi-source",
            date=datetime.combine(date_to, time()) if date_to else None,
            digest="",
            sections=[],
            original_message_id="issue:%s" % issue,
            metadata={
                "date_from": date_from.isoformat() if date_from else "",
                "date_to": date_to.isoformat() if date_to else "",
            },
        )
        payload_candidates = self._source_candidate_items(candidates)
        LOGGER.info(
            "column source candidates selected=%d ai=%d money=%d other=%d",
            len(payload_candidates),
            sum(1 for item in payload_candidates if item["bucket"] == "ai"),
            sum(1 for item in payload_candidates if item["bucket"] == "money"),
            sum(1 for item in payload_candidates if item["bucket"] == "other"),
        )
        if self.config.translation_enabled and self.config.api_key and payload_candidates:
            try:
                return self._generate_with_model(article, payload_candidates)
            except TranslationError as exc:
                self.last_error = str(exc)
                LOGGER.warning("column digest generation failed: %s; using deterministic fallback", exc)
        return self._fallback_digest(article, payload_candidates)

    def _reset_trace(self) -> None:
        self.last_model_payload = None
        self.last_http_response_raw = ""
        self.last_model_content = ""
        self.last_model_json = None
        self.last_error = ""

    def _candidate_items(self, article: Article) -> List[Dict[str, Any]]:
        candidates = []
        for section in article.sections:
            for item in section.items:
                if not self._is_useful_item(item):
                    continue
                text = "%s %s %s" % (section.title, item.title, item.summary)
                candidates.append(
                    {
                        "bucket": self._bucket_for(text),
                        "category": section.title,
                        "title": item.title,
                        "summary": item.summary,
                        "links": item.links[:3],
                    }
                )
        return candidates

    @staticmethod
    def _source_candidate_items(candidates: List[SourceCandidate]) -> List[Dict[str, Any]]:
        items = []
        for candidate in candidates:
            items.append(
                {
                    "bucket": candidate.category_hint or "other",
                    "category": candidate.source,
                    "title": candidate.title,
                    "summary": candidate.summary,
                    "links": [candidate.url] if candidate.url else [],
                    "source": candidate.source,
                    "source_label": _source_label(candidate.source),
                    "score": candidate.score,
                    "published_at": candidate.published_at.isoformat() if candidate.published_at else "",
                    "metadata": candidate.metadata,
                    "section_hint": candidate.section_hint,
                    "topic_tags": candidate.topic_tags,
                    "evergreen": candidate.evergreen,
                    "selection_reason": candidate.selection_reason,
                    "content_type": candidate.content_type,
                }
            )
        return items

    @staticmethod
    def _is_useful_item(item: ArticleItem) -> bool:
        text = "%s %s" % (item.title, item.summary)
        if not text.strip():
            return False
        if NOISE_PATTERN.search(text):
            return False
        return True

    @staticmethod
    def _bucket_for(text: str) -> str:
        if MONEY_STRONG_PATTERN.search(text):
            return "money"
        if AI_PATTERN.search(text):
            return "ai"
        if MONEY_PATTERN.search(text):
            return "money"
        return "other"

    def _generate_with_model(self, article: Article, candidates: List[Dict[str, Any]]) -> ColumnDigest:
        payload = self._payload(article, candidates)
        self.last_model_payload = payload
        LOGGER.info(
            "sending column digest request model=%s endpoint=%s candidates=%d",
            self.config.model,
            self.config.endpoint(),
            min(len(candidates), 36),
        )
        request = urllib.request.Request(
            self.config.endpoint(),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": "Bearer %s" % self.config.api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = getattr(response, "status", None) or getattr(response, "code", None)
                raw = response.read().decode("utf-8")
                self.last_http_response_raw = raw
                LOGGER.info("column digest response received status=%s chars=%d", status, len(raw))
        except urllib.error.HTTPError as exc:
            body = _safe_response_body(exc)
            LOGGER.warning("column digest request failed status=%s body=%s", exc.code, body)
            raise TranslationError("HTTP %s from column digest endpoint" % exc.code) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            raise TranslationError(str(exc)) from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            LOGGER.warning("column digest response is not JSON: %s", _truncate(raw))
            raise TranslationError("column digest response was not valid JSON") from exc
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            LOGGER.warning("unexpected column digest response shape: %s", _truncate(json.dumps(data, ensure_ascii=False)))
            raise TranslationError("unexpected column digest response shape") from exc
        self.last_model_content = content
        return self._digest_from_json(article, candidates, content)

    def _payload(self, article: Article, candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
        content = {
            "brand": "AI、金钱与碳基生物",
            "source_title": article.title,
            "source_date": article.date.isoformat() if article.date else "",
            "candidates": candidates[:36],
            "market_context": [item for item in candidates if item.get("content_type") == "market_snapshot"][:12],
            "knowledge_context": [item for item in candidates if item.get("content_type") == "knowledge"][:6],
            "news_candidates": [item for item in candidates if item.get("content_type") not in {"market_snapshot", "knowledge"}][:30],
            "sections": [
                {"key": "ai", "title": "AI", "quota": "2-3"},
                {"key": "money", "title": "金钱", "quota": "market snapshot first, then 1-2 items"},
                {"key": "carbon", "title": "碳基生物碎碎念", "quota": "one human commentary paragraph"},
            ],
        }
        return {
            "model": self.config.model,
            "temperature": 0.45,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are writing a Chinese WeChat column named 'AI、金钱与碳基生物'. "
                        "Use candidate tech-news items as factual input. Return only JSON with title, issue, intro, sections. "
                        "Return a single valid JSON object. Do not return markdown. Do not omit quotes. "
                        "The output must have exactly three sections with keys ai, money, carbon. "
                        "The sections field must be an array, not an object. "
                        "AI section: 2-3 items about current AI direction: labs, models, tools, agents, research, infrastructure, or AI startups. "
                        "Money section: the first item must be a neutral market thermometer based on market_context when market_context exists; "
                        "then write 1-2 items from explicit Money candidates about macroeconomics, financial markets, company finance, "
                        "funding, IPOs, acquisitions, earnings, revenue, profit, valuation, Web3, chips capex, or business model shifts. "
                        "Do not repackage generic AI tools, GitHub projects, or agent engineering news as Money items unless the source candidate clearly discusses funding, revenue, pricing, profit, acquisition, earnings, capex, or valuation. "
                        "For the market thermometer, report the data plainly and do not infer causes; the renderer will format market data as a compact table. "
                        "For the market thermometer significance, write only one short observation about the data pattern; do not write boilerplate such as 'read it as a thermometer', 'not investment advice', or 'do not explain the world with it'. "
                        "Write the market thermometer only once. The second Money item must be non-market news or a money knowledge card. "
                        "Do not infer causes from price moves unless a news candidate explicitly states the cause. Do not give investment advice. "
                        "Carbon section: no items; write a required 150-300 Chinese-character commentary field based on the first two sections. "
                        "It should feel like a real person's daily note: relaxed, observant, slightly witty, and easy to edit by a human. "
                        "It may connect the dots, complain lightly, or mention learning takeaways, but must not invent facts, chase hot takes, or be vulgar. "
                        "Each news item must include title, summary, significance, source_indexes. "
                        "For each item, write in Chinese and cover: what happened, why it matters, and how readers should read the signal. "
                        "Evergreen knowledge cards are not news; use them only as learning context when they help explain the current signals. "
                        "News candidates are the main dish; knowledge cards are explanatory background. "
                        "Do not translate mechanically. Readers must understand the news without opening links. "
                        "Source indexes are 0-based candidate indexes."
                    ),
                },
                {"role": "user", "content": json.dumps(content, ensure_ascii=False)},
            ],
        }

    def _digest_from_json(
        self,
        article: Article,
        candidates: List[Dict[str, Any]],
        content: str,
    ) -> ColumnDigest:
        try:
            parsed = json.loads(_strip_json_fence(content))
        except json.JSONDecodeError as exc:
            LOGGER.warning("column digest model content was not JSON: %s", _truncate(content))
            raise TranslationError("column digest model content was not valid JSON") from exc
        self.last_model_json = parsed
        sections = []
        raw_sections = {}
        for section in parsed.get("sections", []):
            if isinstance(section, dict):
                raw_sections[section.get("key")] = section
        for key, title, subtitle in _section_specs():
            raw_section = raw_sections.get(key, {})
            items = []
            for raw_item in raw_section.get("items", []):
                links = []
                source_labels = []
                source_candidates = []
                for index in raw_item.get("source_indexes", []):
                    if isinstance(index, int) and 0 <= index < len(candidates):
                        candidate = candidates[index]
                        source_candidates.append(candidate)
                        links.extend(candidate.get("links", []))
                        source_labels.append(candidate.get("source_label") or candidate.get("source", ""))
                content_type = _item_content_type(raw_item, source_candidates)
                items.append(
                    ColumnItem(
                        title=raw_item.get("title", "科技动态"),
                        summary=raw_item.get("summary", ""),
                        significance=raw_item.get("significance", ""),
                        source_links=_dedupe_links(links),
                        source_label=_dedupe_source_labels(source_labels),
                        content_type=content_type,
                        metadata=_item_metadata(content_type, source_candidates),
                    )
                )
            sections.append(
                ColumnSection(
                    key=key,
                    title=title,
                    subtitle=subtitle,
                    items=items,
                    commentary=raw_section.get("commentary", ""),
                )
            )
        if not sections[0].items and not sections[1].items:
            raise TranslationError("column digest response did not include news items")
        _ensure_money_followup(sections, candidates)
        if len(sections) >= 3 and sections[2].key == "carbon" and not sections[2].commentary.strip():
            sections[2].commentary = _carbon_commentary(sections)
        return ColumnDigest(
            title=parsed.get("title") or self._default_title(article),
            issue=parsed.get("issue") or self._issue(article),
            date=article.date,
            intro=parsed.get("intro") or "今天继续观察 AI、金钱和碳基生物之间的互相拉扯。",
            sections=sections,
            source=article.source,
            original_message_id=article.original_message_id,
            metadata=dict(article.metadata, column_digest="true", generated_by="model"),
        )

    def _fallback_digest(self, article: Article, candidates: List[Dict[str, Any]]) -> ColumnDigest:
        ai_items = [item for item in candidates if item["bucket"] == "ai"][:3]
        market_items = [item for item in candidates if item.get("content_type") == "market_snapshot"]
        non_market_money_items = [
            item for item in candidates if item["bucket"] == "money" and item.get("content_type") != "market_snapshot"
        ]
        money_items = market_items[:4] + non_market_money_items[:2]
        sections = [
            ColumnSection("ai", "🤖 一、AI", "", [_fallback_item(item) for item in ai_items]),
            ColumnSection("money", "💰 二、金钱", "", [_fallback_item(item) for item in money_items]),
            ColumnSection(
                "carbon",
                "🧬 三、碳基生物碎碎念",
                "",
                [],
                "这是一版未经过模型改写的兜底草稿，只能说明候选池里出现了哪些信号，不能直接代表正式选题判断。建议先检查模型日志，再决定是否发布。",
            ),
        ]
        return ColumnDigest(
            title=self._default_title(article),
            issue=self._issue(article),
            date=article.date,
            intro="模型生成未成功，下面是从多来源候选池里机械筛出的待改写草稿。",
            sections=sections,
            source=article.source,
            original_message_id=article.original_message_id,
            metadata=dict(article.metadata, column_digest="true", generated_by="fallback"),
        )

    @staticmethod
    def _default_title(article: Article) -> str:
        return "AI、金钱与碳基生物｜%s" % ColumnDigestGenerator._issue(article)

    @staticmethod
    def _issue(article: Article) -> str:
        if article.date:
            return article.date.strftime("%Y-%m-%d")
        return "今日情报"


class ColumnDigestHTMLRenderer:
    def render(self, digest: ColumnDigest) -> str:
        pieces = [
            '<section style="margin:0 auto;padding:0 2px;color:#1f2937;font-size:16px;'
            'line-height:1.78;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;">',
            '<p style="margin:0 0 8px;font-size:22px;line-height:1.35;font-weight:700;color:#111827;">%s</p>'
            % escape(digest.title),
            '<p style="margin:0 0 18px;color:#6b7280;font-size:13px;">今日情报系列：%s</p>'
            % escape(digest.issue),
        ]
        if digest.intro:
            pieces.append(
                '<section style="margin:0 0 22px;padding:12px 14px;border-left:4px solid #111827;'
                'background:#f8fafc;color:#374151;"><p style="margin:0;">%s</p></section>'
                % escape(digest.intro)
            )
        for section in digest.sections:
            pieces.append(self._render_section(section))
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_section(self, section: ColumnSection) -> str:
        pieces = [
            '<section style="margin:28px 0 0;">',
            '<p style="margin:0 0 4px;font-size:18px;font-weight:700;color:#111827;">%s</p>'
            % escape(section.title),
        ]
        if section.subtitle:
            pieces.append('<p style="margin:0 0 14px;color:#6b7280;font-size:13px;">%s</p>' % escape(section.subtitle))
        if section.commentary:
            pieces.append(
                '<section style="margin:0 0 18px;padding:14px;background:#fff7ed;border:1px solid #fed7aa;'
                'border-radius:6px;color:#7c2d12;"><p style="margin:0;">%s</p></section>'
                % escape(section.commentary)
            )
        if section.key == "money":
            market_items = [item for item in section.items if item.content_type == "market_snapshot"]
            rest_items = [item for item in section.items if item.content_type != "market_snapshot"]
            next_index = 1
            if market_items:
                pieces.append(self._render_market_thermometer(next_index, market_items))
                next_index += 1
            for index, item in enumerate(rest_items, start=next_index):
                pieces.append(self._render_item(index, item))
        else:
            for index, item in enumerate(section.items, start=1):
                pieces.append(self._render_item(index, item))
        if not section.items and not section.commentary:
            pieces.append('<p style="margin:0 0 12px;color:#6b7280;">今日暂无高价值信号。</p>')
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_market_thermometer(self, index: int, items: List[ColumnItem]) -> str:
        rows = []
        seen_rows = set()
        source_labels = []
        observation = _market_observation_from_items(items)
        for item in items:
            market_rows = item.metadata.get("market_items") or [_market_row_from_column_item(item)]
            for row in market_rows:
                key = str(row.get("label") or row.get("title") or "")
                if key and key not in seen_rows:
                    rows.append(row)
                    seen_rows.add(key)
            if item.source_label:
                for label in item.source_label.split(" / "):
                    if label and label not in source_labels:
                        source_labels.append(label)
        core_rows, extra_rows = _split_market_rows(rows)
        pieces = [
            '<section style="margin:0 0 18px;padding:14px 14px 12px;background:#f8fafc;'
            'border:1px solid #d1d5db;border-radius:6px;">',
            '<p style="margin:0 0 10px;font-weight:700;color:#111827;">'
            '<span style="color:#111827;">%02d.</span> 市场温度计</p>' % index,
            '<p style="margin:0 0 8px;color:#6b7280;font-size:13px;">核心指标</p>',
            '<table style="width:100%;border-collapse:separate;border-spacing:0 8px;">',
        ]
        for left, right in _pairs(core_rows):
            pieces.append("<tr>%s%s</tr>" % (_render_market_cell(left), _render_market_cell(right)))
        pieces.append("</table>")
        if extra_rows:
            pieces.append(
                '<p style="margin:6px 0 0;color:#6b7280;font-size:13px;">补充观察：%s</p>'
                % escape("；".join(_compact_market_row(row) for row in extra_rows))
            )
        if observation:
            pieces.append(
                '<section style="margin:10px 0 0;padding:10px 12px;background:#ffffff;border-left:3px solid #111827;">'
                '<p style="margin:0 0 2px;color:#6b7280;font-size:13px;">今日读法</p>'
                '<p style="margin:0;color:#374151;font-size:14px;line-height:1.65;">%s</p>'
                '</section>' % escape(observation)
            )
        pieces.append('<p style="margin:10px 0 0;color:#6b7280;font-size:13px;">仅作市场温度观察，不构成投资建议。</p>')
        if source_labels:
            pieces.append(
                '<p style="margin:6px 0 0;color:#6b7280;font-size:13px;">数据来源：%s</p>'
                % escape(" / ".join(source_labels))
            )
        pieces.append("</section>")
        return "\n".join(pieces)

    def _render_item(self, index: int, item: ColumnItem) -> str:
        pieces = [
            '<section style="margin:0 0 18px;padding:14px 14px 12px;background:#ffffff;'
            'border:1px solid #e5e7eb;border-radius:6px;">',
            '<p style="margin:0 0 8px;font-weight:700;color:#111827;">'
            '<span style="color:#111827;">%02d.</span> %s</p>' % (index, escape(item.title)),
            '<p style="margin:0 0 8px;color:#374151;">%s</p>' % escape(item.summary),
        ]
        if item.significance:
            pieces.append('<p style="margin:0 0 10px;color:#4b5563;">%s</p>' % escape(item.significance))
        if item.source_label:
            source_text = "来源：%s" % escape(item.source_label)
            if item.source_links:
                links = []
                for link_index, link in enumerate(item.source_links, start=1):
                    links.append(
                        '<a href="%s" style="color:#2563eb;text-decoration:none;">来源%s</a>'
                        % (escape(link, quote=True), link_index)
                    )
                source_text = "%s  %s" % (source_text, "  ".join(links))
            pieces.append('<p style="margin:0;color:#6b7280;font-size:13px;">%s</p>' % source_text)
        elif item.source_links:
            links = []
            for link_index, link in enumerate(item.source_links, start=1):
                links.append(
                    '<a href="%s" style="color:#2563eb;text-decoration:none;">来源%s</a>'
                    % (escape(link, quote=True), link_index)
                )
            pieces.append('<p style="margin:0;color:#6b7280;font-size:13px;">%s</p>' % "  ".join(links))
        pieces.append("</section>")
        return "\n".join(pieces)


def _section_specs():
    return (
        ("ai", "🤖 一、AI", ""),
        ("money", "💰 二、金钱", ""),
        ("carbon", "🧬 三、碳基生物碎碎念", ""),
    )


def _fallback_item(candidate: Dict[str, Any]) -> ColumnItem:
    source_label = candidate.get("source_label") or _source_label(candidate.get("source") or candidate.get("category", ""))
    content_type = candidate.get("content_type", "news")
    return ColumnItem(
        title=candidate["title"] or "科技动态",
        summary=candidate["summary"],
        significance="这是候选源里的原始信号，还没有被模型改写成正式中文栏目。",
        source_links=candidate["links"],
        source_label=source_label,
        content_type=content_type,
        metadata=_item_metadata(content_type, [candidate]),
    )


def _ensure_money_followup(sections: List[ColumnSection], candidates: List[Dict[str, Any]]) -> None:
    money_section = None
    for section in sections:
        if section.key == "money":
            money_section = section
            break
    if not money_section:
        return
    if any(item.content_type != "market_snapshot" for item in money_section.items):
        return
    followup = _first_money_followup_candidate(candidates)
    if followup:
        money_section.items.append(_fallback_item(followup))


def _first_money_followup_candidate(candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
    for preferred_type in ("news", "knowledge"):
        for candidate in candidates:
            if candidate.get("bucket") != "money":
                continue
            if candidate.get("content_type") == "market_snapshot":
                continue
            if preferred_type == "news" and candidate.get("content_type") == "knowledge":
                continue
            if preferred_type == "knowledge" and candidate.get("content_type") != "knowledge":
                continue
            return candidate
    return {}


def _item_content_type(raw_item: Dict[str, Any], source_candidates: List[Dict[str, Any]]) -> str:
    if raw_item.get("content_type"):
        return raw_item["content_type"]
    if source_candidates and all(candidate.get("content_type") == "market_snapshot" for candidate in source_candidates):
        return "market_snapshot"
    return "news"


def _item_metadata(content_type: str, source_candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
    if content_type != "market_snapshot":
        return {}
    rows = [_market_row_from_candidate(candidate) for candidate in source_candidates if candidate.get("content_type") == "market_snapshot"]
    return {"market_items": rows} if rows else {}


def _market_row_from_candidate(candidate: Dict[str, Any]) -> Dict[str, str]:
    metadata = candidate.get("metadata") or {}
    return {
        "label": str(metadata.get("label") or candidate.get("title") or "市场数据"),
        "price": str(metadata.get("price") or metadata.get("close") or metadata.get("price_usd") or candidate.get("summary") or ""),
        "change_text": str(metadata.get("change_text") or ""),
        "title": str(candidate.get("title") or ""),
        "symbol_or_coin": str(metadata.get("symbol_or_coin") or metadata.get("symbol") or metadata.get("coin_id") or ""),
    }


def _market_row_from_column_item(item: ColumnItem) -> Dict[str, str]:
    return {
        "label": item.title,
        "price": item.summary,
        "change_text": _clean_market_observation(item.significance),
        "title": item.title,
    }


def _split_market_rows(rows: List[Dict[str, str]]):
    ordered = sorted(rows, key=_market_row_priority)
    return ordered[:6], ordered[6:]


def _market_row_priority(row: Dict[str, str]) -> int:
    value = " ".join(str(row.get(key, "")).lower() for key in ("label", "title", "symbol_or_coin"))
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


def _pairs(rows: List[Dict[str, str]]):
    for index in range(0, len(rows), 2):
        left = rows[index]
        right = rows[index + 1] if index + 1 < len(rows) else None
        yield left, right


def _render_market_cell(row: Dict[str, str]) -> str:
    if row is None:
        return '<td style="width:50%;padding:0 4px;"></td>'
    change_text = str(row.get("change_text") or "")
    change_html = ""
    if change_text:
        change_html = '<p style="margin:2px 0 0;color:#6b7280;font-size:12px;line-height:1.35;">%s</p>' % escape(change_text)
    return (
        '<td style="width:50%%;padding:0 4px;vertical-align:top;">'
        '<section style="padding:8px 8px;background:#ffffff;border:1px solid #e5e7eb;border-radius:4px;">'
        '<p style="margin:0;font-weight:700;color:#111827;font-size:14px;line-height:1.35;">%s</p>'
        '<p style="margin:2px 0 0;color:#374151;font-size:14px;line-height:1.35;">%s</p>'
        '%s'
        '</section>'
        '</td>'
        % (
            escape(str(row.get("label") or row.get("title") or "市场数据")),
            escape(str(row.get("price") or row.get("summary") or "")),
            change_html,
        )
    )


def _compact_market_row(row: Dict[str, str]) -> str:
    label = str(row.get("label") or row.get("title") or "市场数据")
    price = str(row.get("price") or row.get("summary") or "")
    change = str(row.get("change_text") or "").replace("相对开盘约变化 ", "").replace("24 小时变化约为 ", "")
    return "%s %s %s" % (label, price, change)


def _market_observation_from_items(items: List[ColumnItem]) -> str:
    for text in [item.significance for item in items] + [item.summary for item in items]:
        cleaned = _clean_market_observation(text)
        if _is_useful_market_observation(cleaned):
            return cleaned
    return ""


def _clean_market_observation(text: str) -> str:
    if not text:
        return ""
    cleaned = " ".join(str(text).split())
    replacements = (
        r"^把这组数据当作温度计读就够了[:：]\s*",
        r"^把这组数据当作市场温度计读就够了[:：]\s*",
        r"^今天的市场温度计显示[:：]\s*",
        r"^市场温度计显示[:：]\s*",
        r"它适合帮助读者校准当天的市场背景[，,。；;]?",
        r"适合帮助读者校准当天的市场背景[，,。；;]?",
        r"不适合单独拿来解释世界[，,。；;]?",
        r"不要用它单独解释世界[，,。；;]?",
        r"不要据此推断因果[，,。；;]?",
        r"不推断原因[，,。；;]?",
        r"不构成(?:任何)?投资建议[，,。；;]?",
        r"仅作(?:市场温度)?观察[，,。；;]?",
        r"只看数据[，,。；;]?",
    )
    for pattern in replacements:
        cleaned = re.sub(pattern, "", cleaned)
    cleaned = re.sub(r"[，,]\s*[。；;]", "。", cleaned)
    cleaned = re.sub(r"。{2,}", "。", cleaned)
    cleaned = re.sub(r"\s+([，。；：])", r"\1", cleaned)
    cleaned = cleaned.strip(" ，,。；;")
    if cleaned and cleaned[-1] not in "。.!?！？":
        cleaned += "。"
    return cleaned


def _is_useful_market_observation(text: str) -> bool:
    if not text:
        return False
    generic = {
        "主要资产走势分化。",
        "市场走势分化。",
        "数据每天动。",
        "市场数据分化。",
    }
    if text in generic:
        return False
    return len(text) >= 12


def _carbon_commentary(sections: List[ColumnSection]) -> str:
    ai_titles = [item.title for item in sections[0].items[:2]] if sections else []
    money_titles = [item.title for item in sections[1].items[:1]] if len(sections) > 1 else []
    ai_text = "、".join(ai_titles) or "AI 工具继续往实际工作里钻"
    money_text = "、".join(money_titles) or "钱还在给技术进步标价"
    return (
        "今天这几条放在一起看，感觉很像普通人的学习日常：%s，%s。"
        "一边是工具越来越会干活，一边是成本、价格和商业模式提醒我们别只看演示。"
        "我会先把它们当成路标，而不是结论：少一点追热点，多一点观察谁真的改变了工作流。"
    ) % (ai_text, money_text)


def _source_label(source: str) -> str:
    labels = {
        "hackernews": "Hacker News",
        "hackernews_ai": "Hacker News",
        "arxiv": "arXiv",
        "github": "GitHub",
        "github_ai": "GitHub",
        "money_market": "市场数据",
        "coingecko": "CoinGecko",
        "knowledge_cards": "知识卡",
        "ai_news": "AI News",
        "money_news": "Money News",
        "tldr": "TLDR",
        "multi-source": "多来源",
    }
    return labels.get((source or "").lower(), source or "")


def _dedupe_source_labels(labels: List[str]) -> str:
    result = []
    for label in labels:
        if label and label not in result:
            result.append(label)
    return " / ".join(result)


def _truncate(value: str, limit: int = 600) -> str:
    if len(value) <= limit:
        return value
    return value[:limit] + "...[truncated]"


def _safe_response_body(exc: urllib.error.HTTPError) -> str:
    try:
        return _truncate(exc.read().decode("utf-8", errors="replace"))
    except Exception:
        return ""
