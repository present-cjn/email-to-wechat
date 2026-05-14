import json
import logging
import urllib.error
import urllib.request
from typing import Any, Dict

from .config import OpenAIConfig
from .models import Article, ArticleItem, ArticleSection

LOGGER = logging.getLogger(__name__)


class TranslationError(RuntimeError):
    pass


class OpenAICompatibleTranslator:
    def __init__(self, config: OpenAIConfig, timeout: int = 60) -> None:
        self.config = config
        self.timeout = timeout

    def translate(self, article: Article) -> Article:
        if not self.config.translation_enabled:
            return article
        if not self.config.api_key:
            LOGGER.warning("translation enabled but OPENAI_API_KEY is empty; keeping original article")
            return article

        payload = self._payload(article)
        request = urllib.request.Request(
            self.config.endpoint(),
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": "Bearer %s" % self.config.api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise TranslationError(str(exc)) from exc

        content = self._extract_content(data)
        return self._article_from_json(article, content)

    def _payload(self, article: Article) -> Dict[str, Any]:
        content = {
            "title": article.title,
            "digest": article.digest,
            "sections": [
                {
                    "title": section.title,
                    "body": section.body,
                    "items": [
                        {"title": item.title, "summary": item.summary}
                        for item in section.items
                    ],
                }
                for section in article.sections
            ],
        }
        return {
            "model": self.config.model,
            "temperature": 0.2,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Translate the newsletter into %s for a WeChat public account draft. "
                        "Use natural, concise Chinese. Do not write Markdown or HTML. "
                        "Return only JSON with keys title, digest, sections. "
                        "sections must be a list of objects with title, body, and items. "
                        "items must keep the same order and count as the input, with title and summary only. "
                        "Do not add, remove, translate, or invent URLs."
                    )
                    % self.config.target_language,
                },
                {"role": "user", "content": json.dumps(content, ensure_ascii=False)},
            ],
        }

    @staticmethod
    def _extract_content(data: Dict[str, Any]) -> str:
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise TranslationError("unexpected translation response shape") from exc

    @staticmethod
    def _article_from_json(original: Article, content: str) -> Article:
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise TranslationError("translation response was not JSON") from exc
        sections = []
        translated_sections = parsed.get("sections", [])
        for index, original_section in enumerate(original.sections):
            translated_section = translated_sections[index] if index < len(translated_sections) else {}
            translated_items = translated_section.get("items", [])
            items = []
            for item_index, original_item in enumerate(original_section.items):
                translated_item = translated_items[item_index] if item_index < len(translated_items) else {}
                items.append(
                    ArticleItem(
                        title=translated_item.get("title") or original_item.title,
                        summary=translated_item.get("summary") or original_item.summary,
                        links=list(original_item.links),
                    )
                )
            body = translated_section.get("body") or original_section.body
            sections.append(
                ArticleSection(
                    title=translated_section.get("title") or original_section.title,
                    body=body,
                    links=list(original_section.links),
                    items=items,
                )
            )
        if not sections:
            raise TranslationError("translation response did not include sections")
        return Article(
            title=parsed.get("title") or original.title,
            source=original.source,
            date=original.date,
            digest=parsed.get("digest") or original.digest,
            sections=sections,
            original_message_id=original.original_message_id,
            metadata=dict(original.metadata, translated="true"),
        )
