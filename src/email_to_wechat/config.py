import os
from dataclasses import dataclass, field
from typing import Dict, List


class ConfigError(ValueError):
    pass


def _load_dotenv(path: str) -> Dict[str, str]:
    values = {}
    if not path or not os.path.exists(path):
        return values
    with open(path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            values[key] = value
    return values


def _get_bool(values: Dict[str, str], key: str, default: bool) -> bool:
    raw = values.get(key, os.environ.get(key))
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(values: Dict[str, str], key: str, default: int) -> int:
    raw = values.get(key, os.environ.get(key))
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError("%s must be an integer" % key) from exc


def _get(values: Dict[str, str], key: str, default: str = "") -> str:
    return values.get(key, os.environ.get(key, default))


def _get_list(values: Dict[str, str], key: str, default: str = "") -> List[str]:
    raw = _get(values, key, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class MailRuleConfig:
    from_contains: str = "tldr"
    subject_contains: str = "tldr"
    match_all: bool = False


@dataclass(frozen=True)
class ImapConfig:
    host: str
    port: int
    username: str
    password: str
    mailbox: str = "INBOX"
    use_ssl: bool = True
    timeout_seconds: int = 15

    def missing_fields(self) -> List[str]:
        missing = []
        for key in ("host", "username", "password"):
            if not getattr(self, key):
                missing.append("IMAP_%s" % key.upper())
        return missing


@dataclass(frozen=True)
class OpenAIConfig:
    base_url: str
    api_key: str
    model: str
    translation_enabled: bool
    target_language: str

    def endpoint(self) -> str:
        return self.base_url.rstrip("/") + "/chat/completions"


@dataclass(frozen=True)
class WeChatConfig:
    app_id: str
    app_secret: str
    author: str
    cover_media_id: str
    need_open_comment: int = 0
    only_fans_can_comment: int = 0

    def missing_fields(self) -> List[str]:
        missing = []
        for env_key, attr in (
            ("WECHAT_APP_ID", "app_id"),
            ("WECHAT_APP_SECRET", "app_secret"),
            ("WECHAT_COVER_MEDIA_ID", "cover_media_id"),
        ):
            if not getattr(self, attr):
                missing.append(env_key)
        return missing


@dataclass(frozen=True)
class SourceConfig:
    ai_rss_urls: List[str] = field(default_factory=list)
    money_rss_urls: List[str] = field(default_factory=list)
    market_symbols: List[str] = field(default_factory=list)
    coingecko_ids: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class AppConfig:
    log_level: str
    state_db: str
    imap: ImapConfig
    mail_rule: MailRuleConfig
    openai: OpenAIConfig
    wechat: WeChatConfig
    sources: SourceConfig = field(default_factory=SourceConfig)

    @classmethod
    def from_env_file(cls, path: str = ".env") -> "AppConfig":
        values = _load_dotenv(path)
        return cls(
            log_level=_get(values, "APP_LOG_LEVEL", "INFO"),
            state_db=_get(values, "STATE_DB", ".state/email_to_wechat.sqlite"),
            imap=ImapConfig(
                host=_get(values, "IMAP_HOST"),
                port=_get_int(values, "IMAP_PORT", 993),
                username=_get(values, "IMAP_USERNAME"),
                password=_get(values, "IMAP_PASSWORD"),
                mailbox=_get(values, "IMAP_MAILBOX", "INBOX"),
                use_ssl=_get_bool(values, "IMAP_SSL", True),
                timeout_seconds=_get_int(values, "IMAP_TIMEOUT", 15),
            ),
            mail_rule=MailRuleConfig(
                from_contains=_get(values, "MAIL_RULE_FROM", "tldr"),
                subject_contains=_get(values, "MAIL_RULE_SUBJECT", "tldr"),
                match_all=_get_bool(values, "MAIL_RULE_ALL", False),
            ),
            openai=OpenAIConfig(
                base_url=_get(values, "OPENAI_BASE_URL", "https://api.openai.com/v1"),
                api_key=_get(values, "OPENAI_API_KEY"),
                model=_get(values, "OPENAI_MODEL", "gpt-4o-mini"),
                translation_enabled=_get_bool(values, "TRANSLATION_ENABLED", False),
                target_language=_get(values, "TRANSLATION_TARGET_LANGUAGE", "zh-CN"),
            ),
            wechat=WeChatConfig(
                app_id=_get(values, "WECHAT_APP_ID"),
                app_secret=_get(values, "WECHAT_APP_SECRET"),
                author=_get(values, "WECHAT_AUTHOR"),
                cover_media_id=_get(values, "WECHAT_COVER_MEDIA_ID"),
                need_open_comment=_get_int(values, "WECHAT_NEED_OPEN_COMMENT", 0),
                only_fans_can_comment=_get_int(values, "WECHAT_ONLY_FANS_CAN_COMMENT", 0),
            ),
            sources=SourceConfig(
                ai_rss_urls=_get_list(values, "AI_RSS_URLS"),
                money_rss_urls=_get_list(values, "MONEY_RSS_URLS"),
                market_symbols=_get_list(values, "MARKET_SYMBOLS", "qqq.us,spy.us,smh.us,gld.us,uso.us,ashr.us,kweb.us,uup.us"),
                coingecko_ids=_get_list(values, "COINGECKO_IDS", "bitcoin,ethereum"),
            ),
        )

    def validation_warnings(self) -> List[str]:
        warnings = []
        for field in self.imap.missing_fields():
            warnings.append("missing %s" % field)
        if self.openai.translation_enabled and not self.openai.api_key:
            warnings.append("missing OPENAI_API_KEY while TRANSLATION_ENABLED=true")
        for field in self.wechat.missing_fields():
            warnings.append("missing %s" % field)
        return warnings
