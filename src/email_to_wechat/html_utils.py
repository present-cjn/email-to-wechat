import re
from html.parser import HTMLParser
from typing import List, Optional


class HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: List[str] = []
        self._href_stack: List[Optional[str]] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "head"}:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in {"p", "div", "section", "article", "br", "tr", "li", "h1", "h2", "h3"}:
            self._chunks.append("\n")
        if tag == "li":
            self._chunks.append("- ")
        if tag == "a":
            href = None
            for name, value in attrs:
                if name == "href":
                    href = value
                    break
            self._href_stack.append(href)

    def handle_endtag(self, tag):
        if tag in {"script", "style", "head"} and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "a" and self._href_stack:
            href = self._href_stack.pop()
            if href and href.startswith(("http://", "https://")):
                self._chunks.append(" (%s)" % href)
        if tag in {"p", "div", "section", "article", "tr", "li", "h1", "h2", "h3"}:
            self._chunks.append("\n")

    def handle_data(self, data):
        if not self._skip_depth:
            self._chunks.append(data)

    def text(self) -> str:
        text = "".join(self._chunks)
        text = re.sub(r"[ \t\r\f\v]+", " ", text)
        text = re.sub(r" *\n *", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


def html_to_text(html: str) -> str:
    parser = HTMLTextExtractor()
    parser.feed(html or "")
    parser.close()
    return parser.text()
