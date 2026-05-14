import email
import imaplib
import logging
import socket
from datetime import date, datetime
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from typing import Iterable, List, Optional

from .config import ImapConfig
from .date_window import format_imap_date
from .models import MailMessage

LOGGER = logging.getLogger(__name__)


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
        LOGGER.info(
            "connecting to IMAP host=%s port=%s ssl=%s timeout=%ss",
            self.config.host,
            self.config.port,
            self.config.use_ssl,
            self.config.timeout_seconds,
        )
        previous_timeout = socket.getdefaulttimeout()
        try:
            if self.config.timeout_seconds > 0:
                socket.setdefaulttimeout(self.config.timeout_seconds)
            if self.config.use_ssl:
                return imaplib.IMAP4_SSL(self.config.host, self.config.port)
            return imaplib.IMAP4(self.config.host, self.config.port)
        except OSError as exc:
            raise MailError("failed to connect to IMAP %s:%s: %s" % (self.config.host, self.config.port, exc)) from exc
        finally:
            socket.setdefaulttimeout(previous_timeout)

    def fetch_recent(
        self,
        limit: int = 10,
        include_seen: bool = False,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
    ) -> List[MailMessage]:
        criteria = self._search_criteria(include_seen=include_seen, date_from=date_from, date_to=date_to)
        with self._connect() as client:
            LOGGER.info("logging in to IMAP as %s", self.config.username)
            client.login(self.config.username, self.config.password)
            LOGGER.info("selecting mailbox %s", self.config.mailbox)
            status, _ = client.select(self.config.mailbox)
            if status != "OK":
                raise MailError("failed to select mailbox %s" % self.config.mailbox)

            LOGGER.info("searching mailbox with criteria=%s", " ".join(criteria))
            status, data = client.uid("search", None, *criteria)
            if status != "OK":
                raise MailError("failed to search mailbox with %s" % criteria)
            uids = data[0].split()
            selected = uids[-limit:] if limit > 0 else uids
            LOGGER.info("found %d candidate messages, selected %d", len(uids), len(selected))
            messages = []
            for uid_bytes in selected:
                uid = uid_bytes.decode("ascii", errors="replace")
                LOGGER.info("fetching message uid=%s with BODY.PEEK[]", uid)
                status, fetched = client.uid("fetch", uid, "(BODY.PEEK[])")
                if status != "OK" or not fetched:
                    raise MailError("failed to fetch uid %s" % uid)
                raw = self._raw_from_fetch(fetched)
                message = parse_email(raw, uid=uid)
                LOGGER.info("fetched uid=%s subject=%r sender=%r", uid, message.subject, message.sender)
                messages.append(message)
            return messages

    @staticmethod
    def _search_criteria(include_seen: bool, date_from: Optional[date], date_to: Optional[date]):
        if date_from or date_to:
            criteria = []
            if date_from:
                criteria.extend(["SINCE", format_imap_date(date_from)])
            if date_to:
                criteria.extend(["BEFORE", format_imap_date(date_to)])
            return tuple(criteria)
        return ("ALL",) if include_seen else ("UNSEEN",)

    @staticmethod
    def _raw_from_fetch(fetched) -> bytes:
        for item in fetched:
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                return item[1]
        raise MailError("fetch response did not include RFC822 bytes")
