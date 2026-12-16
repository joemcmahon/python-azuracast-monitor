"""Make station-supplied text safe to show in Discord messages."""
import re

# Characters Discord treats as markdown: emphasis, strikethrough, spoilers,
# code, masked links, headings, quotes and list markers. A backslash before
# any of them shows the character literally.
_MARKDOWN = re.compile(r"([\\*_~`|\[\]>#-])")


def escape_markdown(text: str) -> str:
    """Escape Discord markdown so track titles etc. render as typed."""
    return _MARKDOWN.sub(r"\\\1", text)
