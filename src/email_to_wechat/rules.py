from dataclasses import dataclass

from .config import MailRuleConfig
from .models import MailMessage


@dataclass(frozen=True)
class MailRule:
    from_contains: str = ""
    subject_contains: str = ""
    match_all: bool = False

    @classmethod
    def from_config(cls, config: MailRuleConfig) -> "MailRule":
        return cls(
            from_contains=config.from_contains.strip().lower(),
            subject_contains=config.subject_contains.strip().lower(),
            match_all=config.match_all,
        )

    def matches(self, message: MailMessage) -> bool:
        if self.match_all:
            return True
        sender = message.sender.lower()
        subject = message.subject.lower()
        if self.from_contains and self.from_contains in sender:
            return True
        if self.subject_contains and self.subject_contains in subject:
            return True
        return False
