import json
import logging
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


class WeChatDraftPublisher:
    API_BASE = "https://api.weixin.qq.com/cgi-bin"

    def __init__(self, config: WeChatConfig, timeout: int = 30) -> None:
        self.config = config
        self.timeout = timeout
        self._access_token = ""

    def publish(self, article: Article, html: str) -> DraftResult:
        access_token = self._get_access_token()
        url = self.API_BASE + "/draft/add?" + urllib.parse.urlencode({"access_token": access_token})
        payload = {
            "articles": [
                {
                    "title": article.title[:64],
                    "author": self.config.author,
                    "digest": article.digest[:120],
                    "content": html,
                    "thumb_media_id": self.config.cover_media_id,
                    "need_open_comment": self.config.need_open_comment,
                    "only_fans_can_comment": self.config.only_fans_can_comment,
                }
            ]
        }
        data = self._post_json(url, payload)
        media_id = data.get("media_id")
        if not media_id:
            raise WeChatError("draft/add did not return media_id: %s" % data)
        return DraftResult(media_id=media_id, raw=data)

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
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise WeChatError(str(exc)) from exc
        if data.get("errcode"):
            raise WeChatError("wechat api error %s: %s" % (data.get("errcode"), data.get("errmsg")))
        return data
