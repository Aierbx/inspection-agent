import re
from collections.abc import Iterator

import jieba


# ASCII boundaries allow identifiers to sit directly next to Chinese text.
_HYPHENATED_TERM = re.compile(
    r"(?<![a-z0-9_])[a-z][a-z0-9]*(?:-[a-z0-9]+)+(?:\.[0-9]+)*(?![a-z0-9_])"
)


def _identifier_matches(text: str) -> Iterator[re.Match[str]]:
    for match in _HYPHENATED_TERM.finditer(text):
        if any(character.isdigit() for character in match.group()):
            yield match


def extract_ids(text: str) -> set[str]:
    return {match.group() for match in _identifier_matches(text.lower())}


def tokenize(text: str) -> list[str]:
    text = text.lower()
    tokens = []
    start = 0

    for match in _identifier_matches(text):
        tokens.extend(jieba.lcut(text[start:match.start()]))
        tokens.append(match.group())
        start = match.end()

    tokens.extend(jieba.lcut(text[start:]))
    return [token for token in tokens if token.strip()]
