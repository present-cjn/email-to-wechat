import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict

from .config import WeChatConfig
from .models import Article

LOGGER = logging.getLogger(__name__)


class WeChatError(RuntimeError):
    pass


@dataclass(frozen=True)
class DraftResult:
    media_id: str
    raw: Dict[str, Any]


@dataclass(frozen=True)
class WeChatCheckResult:
    access_token_ok: bool
    cover_media_ok: bool


class WeChatDraftPublisher:
    API_BASE = "https://api.weixin.qq.com/cgi-bin"
    MAX_TITLE_CHARS = 64
    MAX_DIGEST_CHARS = 120
    MAX_CONTENT_CHARS = 20000

    def __init__(self, config: WeChatConfig, timeout: int = 30) -> None:
        self.config = config
        self.timeout = timeout
        self._access_token = ""

    def publish(self, article: Article, html: str) -> DraftResult:
        payload = self.build_payload(article, html)
        access_token = self._get_access_token()
        url = self.API_BASE + "/draft/add?" + urllib.parse.urlencode({"access_token": access_token})
        LOGGER.info(
            "posting WeChat draft title=%r content_chars=%d digest_chars=%d",
            payload["articles"][0]["title"],
            len(payload["articles"][0]["content"]),
            len(payload["articles"][0]["digest"]),
        )
        data = self._post_json(url, payload)
        media_id = data.get("media_id")
        if not media_id:
            raise WeChatError("draft/add did not return media_id: %s" % data)
        return DraftResult(media_id=media_id, raw=data)

    def build_payload(self, article: Article, html: str) -> Dict[str, Any]:
        self._validate_publish_config(require_cover=True)
        title = _clean_text(article.title) or "未命名草稿"
        digest = _clean_text(article.digest)
        content = (html or "").strip()
        if not content:
            raise WeChatError("wechat draft content is empty")
        if len(content) > self.MAX_CONTENT_CHARS:
            raise WeChatError(
                "wechat draft content is too long: %d chars > %d chars"
                % (len(content), self.MAX_CONTENT_CHARS)
            )
        payload = {
            "articles": [
                {
                    "title": title[: self.MAX_TITLE_CHARS],
                    "author": _clean_text(self.config.author),
                    "digest": digest[: self.MAX_DIGEST_CHARS],
                    "content": content,
                    "thumb_media_id": self.config.cover_media_id,
                    "need_open_comment": self.config.need_open_comment,
                    "only_fans_can_comment": self.config.only_fans_can_comment,
                }
            ]
        }
        return payload

    def check_connection(self, validate_cover: bool = True) -> WeChatCheckResult:
        self._validate_publish_config(require_cover=validate_cover)
        self._get_access_token()
        cover_ok = False
        if validate_cover:
            self._validate_cover_media()
            cover_ok = True
        return WeChatCheckResult(access_token_ok=True, cover_media_ok=cover_ok)

    def _validate_publish_config(self, require_cover: bool = True) -> None:
        missing = []
        if not self.config.app_id:
            missing.append("WECHAT_APP_ID")
        if not self.config.app_secret:
            missing.append("WECHAT_APP_SECRET")
        if require_cover and not self.config.cover_media_id:
            missing.append("WECHAT_COVER_MEDIA_ID")
        if missing:
            raise WeChatError("missing WeChat config: %s" % ", ".join(missing))

    def _get_access_token(self) -> str:
        if self._access_token:
            return self._access_token
        query = urllib.parse.urlencode(
            {
                "grant_type": "client_credential",
                "appid": self.config.app_id,
                "secret": self.config.app_secret,
            }
        )
        url = self.API_BASE + "/token?" + query
        data = self._get_json(url)
        access_token = data.get("access_token")
        if not access_token:
            raise WeChatError("token response did not include access_token: %s" % data)
        self._access_token = access_token
        return access_token

    def _validate_cover_media(self) -> None:
        access_token = self._get_access_token()
        url = self.API_BASE + "/material/get_material?" + urllib.parse.urlencode({"access_token": access_token})
        request = urllib.request.Request(
            url,
            data=json.dumps({"media_id": self.config.cover_media_id}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        body = self._open_bytes(request)
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if data.get("errcode"):
            raise WeChatError("wechat cover media error %s: %s" % (data.get("errcode"), data.get("errmsg")))

    def _get_json(self, url: str) -> Dict[str, Any]:
        request = urllib.request.Request(url, method="GET")
        return self._open_json(request)

    def _post_json(self, url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        return self._open_json(request)

    def _open_json(self, request: urllib.request.Request) -> Dict[str, Any]:
        body = self._open_bytes(request)
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WeChatError("wechat api response was not JSON: %s" % _truncate_body(body)) from exc
        if data.get("errcode"):
            raise WeChatError("wechat api error %s: %s" % (data.get("errcode"), data.get("errmsg")))
        return data

    def _open_bytes(self, request: urllib.request.Request) -> bytes:
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read()
            raise WeChatError("wechat HTTP %s: %s" % (exc.code, _truncate_body(body))) from exc
        except Exception as exc:
            raise WeChatError(str(exc)) from exc


def _clean_text(text: str) -> str:
    return " ".join(str(text or "").split())


def _truncate_body(body: bytes, limit: int = 500) -> str:
    text = body.decode("utf-8", errors="replace")
    if len(text) <= limit:
        return text
    return text[:limit] + "...[truncated]"
