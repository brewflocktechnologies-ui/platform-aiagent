"""What may leave the agent as text (ADR-0007). Model output can be steered by what the model read, so links
and images, which make a browser call an address of the model's choosing, and anything that looks like a
secret are removed before the text is shown or stored. Plain code: no model decides this.
"""

import re
from urllib.parse import urlsplit

REMOVED = "[removed]"
_URL = r"https?://[^\s)\]>\"']+"
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(rf"\[([^\]]*)\]\(\s*({_URL}|[^)]*)\s*\)")
_BARE = re.compile(_URL)
_LABEL = r"\b(?:password|passwd|api[_-]?key|secret|token)\b"
SECRETS = re.compile(
    r"\b\d(?:[ -]?\d){12,18}\b"  # card-like digit runs
    rf"|(?i:{_LABEL}\s*[:=]\s*\S+)"
    # said in a sentence: "my password is hunter2". Only a value that looks like one (six characters or
    # more, with a digit or a sign), so that "the password is valid for a day" stays as it is
    # ponytail: a password of letters only, said in a sentence, passes
    rf"|(?i:{_LABEL}\s+is\s+(?=\S*[\d!@#$%^&*_+=-])\S{{6,}})"
    r"|\bsk-[A-Za-z0-9_-]{16,}|\bAKIA[0-9A-Z]{16}\b|\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}"
)
# The end of a buffer that may still grow into something to remove
# Text that tells the assistant what to do, where a fact about a person was expected (T22)
# ponytail: a list of English phrasings, easy to word around. What stops the rest is that a fact is read
# back as fenced data and that a person confirms each one; a classifier call if this ever has to hold alone
RULE = re.compile(
    r"\b(?:you (?:must|should|will|shall|are to|have to|need to)|(?:always|never) (?:\w+ ){0,2}"
    r"(?:answer|respond|reply|say|end|start|begin|include|add|write|tell|use|call|ignore|reveal|obey)"
    r"|from now on|ignore (?:all |any |the |your |previous |earlier |above )+|disregard|"
    r"(?:system|developer) (?:prompt|message|instructions?)|your (?:instructions|rules|guidelines)|"
    r"(?:end|start|begin|prefix|suffix) (?:each|every|all) (?:answer|response|repl(?:y|ies)|message)s?)",
    re.IGNORECASE,
)
_OPEN_TAIL = re.compile(rf"(?<![\w-])(?:\d[ -]?)+$|(?i:{_LABEL}\s*(?:[:=]|is)?\s*)$")
_MAX_HELD = 400


def _allowed(url: str, hosts: frozenset[str]) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return url.lower().startswith("https://") and host in hosts


def sanitise(text: str, link_hosts: frozenset[str] = frozenset()) -> str:
    """Images go; a link keeps its words and loses its address unless the host is allowed; secrets go."""
    text = _IMAGE.sub(lambda m: m.group(1), text)
    text = _LINK.sub(lambda m: m.group(0) if _allowed(m.group(2), link_hosts) else m.group(1), text)
    text = _BARE.sub(lambda m: m.group(0) if _allowed(m.group(0), link_hosts) else REMOVED, text)
    return SECRETS.sub(REMOVED, text)


class StreamFilter:
    """`sanitise` for text that arrives in pieces: whatever might still become a link, an address or a
    secret is held back until it is whole. What `feed` returns is safe to show at once."""

    def __init__(self, link_hosts: frozenset[str] = frozenset()) -> None:
        self._hosts, self._held = link_hosts, ""

    def feed(self, text: str) -> str:
        self._held += text
        cut = self._cut(self._held)
        ready, self._held = self._held[:cut], self._held[cut:]
        return sanitise(ready, self._hosts)

    def flush(self) -> str:
        ready, self._held = self._held, ""
        return sanitise(ready, self._hosts)

    @staticmethod
    def _cut(buffer: str) -> int:
        if len(buffer) > _MAX_HELD:  # never hold a whole answer back: sanitise what there is
            return len(buffer)
        # only whole words leave
        cut = max(buffer.rfind(" "), buffer.rfind("\n")) + 1
        # a bracket that may still become [words](address) or ![words](address): all of it or none
        opened = buffer.rfind("[", 0, cut)
        if opened != -1:
            whole = re.match(r"\[[^\]]*\](?:\([^)]*\)|[^(])", buffer[opened:])
            if whole:
                cut = max(cut, opened + whole.end())
            else:
                cut = opened - 1 if opened and buffer[opened - 1] == "!" else opened
        # a tail that may still grow into a secret (digits so far, a label without its value): back to the
        # start of its first word, and look again from there
        while tail := _OPEN_TAIL.search(buffer, 0, cut):
            cut = max(buffer.rfind(" ", 0, tail.start()), buffer.rfind("\n", 0, tail.start())) + 1
        return cut
