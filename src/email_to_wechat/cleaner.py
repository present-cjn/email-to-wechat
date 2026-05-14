import re
from typing import Iterable, List


DROP_PATTERNS = (
    r"\bunsubscribe\b",
    r"\bmanage preferences\b",
    r"\bupdate your preferences\b",
    r"\bview (this )?(email|newsletter) in (your )?browser\b",
    r"\badvertise with\b",
    r"\bsponsored\b",
    r"\bthis newsletter is brought to you by\b",
    r"\bprivacy policy\b",
)


def _should_drop(line: str) -> bool:
    lowered = line.lower()
    return any(re.search(pattern, lowered) for pattern in DROP_PATTERNS)


def clean_lines(lines: Iterable[str]) -> List[str]:
    cleaned = []
    previous_blank = False
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            if cleaned and not previous_blank:
                cleaned.append("")
            previous_blank = True
            continue
        if _should_drop(line):
            previous_blank = False
            continue
        cleaned.append(line)
        previous_blank = False
    while cleaned and cleaned[-1] == "":
        cleaned.pop()
    return cleaned


def clean_text(text: str) -> str:
    return "\n".join(clean_lines(text.splitlines()))
