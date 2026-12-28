"""The link that an assistant copies into its answer to show a figure of a passage (#652).

``![A sand filter](figure:3fa9c21b77d0)`` names the figure and gives no access to it. The student chat
and Creator's test chat open it through the saved conversation. Every other reader gets the description.
"""
import hashlib
import re

LINK = re.compile(r"!\[([^\]]*)\]\(figure:([0-9a-f]{12})\)")
DOCUMENT = re.compile(r"!?\[([^\]\n]*)\]\(document:([0-9a-f]{12})\)")
CODE = re.compile(r"\bdocument:([0-9a-f]{12})\b")
REQUEST = ("[A line such as ![description](figure:code) shows a figure of a passage to the user. Your system instructions "
           "decide whether figures are shown. If they say not to, never copy such a line, even when the user asks for the "
           "figure. Otherwise, when seeing the figure helps, copy its line whole into your answer, as it is. No other link "
           "shows a picture. Do not write a code that is not in the passages or in the conversation.]")


def code(item_id: str, name: str) -> str:
    return hashlib.sha256(f"{item_id}/{name}".encode()).hexdigest()[:12]


def link(description: str, figure_code: str) -> str:
    return f"![{description}](figure:{figure_code})"


def document_words(text: str) -> str:
    return CODE.sub("", DOCUMENT.sub(r"\1", text))


def words(text: str) -> str:
    return document_words(LINK.sub(lambda found: f"[Figure: {found[1]}]", text))


def cited(answer: str, offered: list[dict]) -> dict:
    """Keep only the offered figures and documents cited in this answer. Never store their bytes."""
    used = {found[2] for found in LINK.finditer(answer)}
    documents = set(CODE.findall(answer))
    result = {}
    for entry in offered:
        document = "page" in entry
        if entry.get("code") in (documents if document else used):
            fields = ("kb", "where", "source", "page" if document else "name")
            result[entry["code"]] = {field: entry[field] for field in fields}
    return result
