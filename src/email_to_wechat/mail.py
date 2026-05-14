import email
import imaplib
from datetime import datetime
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from typing import Iterable, List, Optional

from .config import ImapConfig
from .models import MailMessage


class MailError(RuntimeError):
    pass


def _decode(value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _decode_payload(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        text = part.get_payload()
        return text if isinstance(text, str) else ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _collect_body(message: Message) -> (str, str):
    text_parts: List[str] = []
    html_parts: List[str] = []

    if message.is_multipart():
        parts: Iterable[Message] = message.walk()
    else:
        parts = [message]

    for part in parts:
        content_type = part.get_content_type()
        disposition = (part.get("Content-Disposition") or "").lower()
        if "attachment" in disposition:
            continue
        if content_type == "text/plain":
            text_parts.append(_decode_payload(part))
        elif content_type == "text/html":
            html_parts.append(_decode_payload(part))

    return "\n\n".join(text_parts).strip(), "\n\n".join(html_parts).strip()


def parse_email(raw_bytes: bytes, uid: str = "") -> MailMessage:
    parsed = email.message_from_bytes(raw_bytes)
    text, html = _collect_body(parsed)
    date = _parse_date(parsed.get("Date"))
    return MailMessage(
        uid=uid,
        message_id=_decode(parsed.get("Message-ID")).strip("<>"),
        sender=_decode(parsed.get("From")),
        subject=_decode(parsed.get("Subject")),
        date=date,
        text=text,
        html=html,
    )


def _parse_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


class ImapMailbox:
    def __init__(self, config: ImapConfig) -> None:
        self.config = config

    def _connect(self):
        if self.config.use_ssl:
            return imaplib.IMAP4_SSL(self.config.host, self.config.port)
        return imaplib.IMAP4(self.config.host, self.config.port)

    def fetch_recent(self, limit: int = 10, include_seen: bool = False) -> List[MailMessage]:
        criteria = "ALL" if include_seen else "UNSEEN"
        with self._connect() as client:
            client.login(self.config.username, self.config.password)
            status, _ = client.select(self.config.mailbox)
            if status != "OK":
                raise MailError("failed to select mailbox %s" % self.config.mailbox)

            status, data = client.uid("search", None, criteria)
            if status != "OK":
                raise MailError("failed to search mailbox with %s" % criteria)
            uids = data[0].split()
            selected = uids[-limit:] if limit > 0 else uids
            messages = []
            for uid_bytes in selected:
                uid = uid_bytes.decode("ascii", errors="replace")
                status, fetched = client.uid("fetch", uid, "(RFC822)")
                if status != "OK" or not fetched:
                    raise MailError("failed to fetch uid %s" % uid)
                raw = self._raw_from_fetch(fetched)
                messages.append(parse_email(raw, uid=uid))
            return messages

    @staticmethod
    def _raw_from_fetch(fetched) -> bytes:
        for item in fetched:
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                return item[1]
        raise MailError("fetch response did not include RFC822 bytes")
