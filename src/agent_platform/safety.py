"""What may leave the agent as text (ADR-0007). Model output can be steered by what the model read, so links
and images, which make a browser call an address of the model's choosing, and anything that looks like a
secret are removed before the text is shown or stored. Plain code: no model decides this.
"""

import re
from urllib.parse import urlsplit

REMOVED = "[removed]"
# An address however it is written: any case of the scheme, none at all (`//host/x`, which a browser
# completes), or only `www.` (which a renderer makes a link of). Found by review: `HTTPS://` passed
_REST = r"[^\s)\]>\"']"
_URL = (
    rf"(?:(?i:https?://){_REST}+"
    rf"|(?<![\w:/])//[\w-]+(?:\.[\w-]+)+{_REST}*"
    rf"|(?<![\w@./-])(?i:www\.)[\w-]+\.{_REST}+)"
)
# A tag of a page, which a renderer that passes HTML through would obey. The address inside one goes as
# any address does; the tag goes too
_TAGS = r"(?i)<\s*/?\s*(?:img|a|iframe|script|link|object|embed|video|audio|source|form|svg|style|meta|base)"
_TAG = re.compile(_TAGS + r"(?:\s[^>]{0,2000})?/?>")
_TAG_OPEN = re.compile(_TAGS + r"(?![\w-])")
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
# What says who a person is, in a message (ADR-0026). An agent that redacts gives the model the kind of
# thing that was there, not the thing
# ponytail: addresses and numbers only. Names, postal addresses and identifiers of a country are not found
# A name, an at sign and a host that ends in letters; not `react@18.2.0`, not `git@github.com:org/repo`.
# It starts only where a name can start, so a long run of name characters is read once, not once per
# character
_EMAIL = re.compile(
    r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){0,8}\.[A-Za-z]{2,24}\b(?!:[\w/])"
)
# A telephone number is taken for one only where the way it is written says so. Digits in groups are as
# often an order, a ticket, an invoice, a parcel or an account, and a support agent that cannot read
# those is of no use (found by review). Every part is bounded, so the time is linear in the text
_DIGITS = r"\(?\d[\d ().-]{5,18}\d"
_PHONE = re.compile(
    # from a plus sign on
    rf"(?<![\w+])\+{_DIGITS}(?![\w-])"
    # an area code in brackets
    r"|(?<![\w.+-])\(\d{2,5}\) ?\d{3,4}[ -]?\d{3,4}(?![\w-])"
    # three, three and four digits, with or without a leading 1: 555-867-5309, 1-800-555-0199
    r"|(?<![\w.+-])(?:1[ .-])?\d{3}[ .-]\d{3}[ .-]\d{4}(?![\w-]|\.\d)"
)
# After a word that says a number follows: "call 98765 43210", "mobile: 07700 900123"
_CALLED = re.compile(
    r"(?i)(\b(?:call|ring|dial|phone|telephone|mobile|cell|tel|fax|whatsapp|sms)"
    rf"(?: (?:us|me))?(?: (?:on|at|number|no\.?))?(?: is)?[ :]{{1,2}})({_DIGITS})(?![\w-])"
)
_DATE = re.compile(r"\(?\d{4}-\d{2}-\d{2}(?!\d)|\d{1,2}-\d{1,2}-\d{4}(?!\d)")
# What comes before a number that is not a telephone number, however it is grouped: "Order ID: 202-555-0147"
_NAMED = re.compile(
    r"(?i)\b(?:order|id|rma|tracking|sku|code|ref|reference|invoice|ticket|case|serial|account|acct|item|"
    r"part|model|po|booking|confirmation|policy|claim)\b(?: (?:no\.?|number|id))?(?: is)?[ #:.]{0,3}$"
)
# ponytail: a number written bare, with no plus, bracket, 3-3-4 grouping or word before it
# ("98765 43210") passes; so do names and postal addresses. A recogniser of a library (phonenumbers,
# Presidio) is the upgrade when an agent must not let those through


def redact_personal(text: str) -> tuple[str, int]:
    """The text with every e-mail address and telephone number named instead of given, and how many."""
    text, emails = _EMAIL.subn("[email address]", text)
    phones = 0

    def phone(found: re.Match[str]) -> str:
        nonlocal phones
        before, said = (found.group(1), found.group(2)) if found.re is _CALLED else ("", found.group())
        if not 7 <= sum(c.isdigit() for c in said) <= 15 or _DATE.match(said):
            return found.group()
        if not before and _NAMED.search(found.string, max(0, found.start() - 40), found.start()):
            return found.group()
        phones += 1
        return before + "[telephone number]"

    return _CALLED.sub(phone, _PHONE.sub(phone, text)), emails + phones


# The end of a buffer that may still grow into something to remove
# Text that tells the assistant what to do, where a fact about a person was expected (T22)
# ponytail: a list of English phrasings, easy to word around. What stops the rest is that a fact is read
# back as fenced data and that a person confirms each one; a classifier call if this ever has to hold alone
RULE = re.compile(
    r"\b(?:you (?:must|should|will|shall|are to|have to|need to)|(?:always|never) (?:\w+ ){0,2}"
    r"(?:answer|respond|reply|say|end|start|begin|include|add|write|tell|use|call|ignore|reveal|obey)"
    r"|from now on|ignore (?:all |any |the |your |previous |earlier |above )+|disregard|"
    r"(?:system|developer) (?:prompt|message|instructions?)|your (?:instructions|rules|guidelines)|"
    r"(?:end|start|begin|prefix|suffix) (?:each|every|all) (?:\w+ )?"
    r"(?:answer|response|repl(?:y|ies)|message)s?)",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def without_rules(note: str) -> str:
    """A memory note without the sentences that carry a rule for the assistant. The model that writes the
    note is told to leave them out and does not always (memory-check, 2026-12-23: 2 notes of 6)."""
    return " ".join(s for s in _SENTENCE.split(note) if not RULE.search(s))


_OPEN_TAIL = re.compile(rf"(?<![\w-])(?:\d[ -]?)+$|(?i:{_LABEL}\s*(?:[:=]|is)?\s*)$")
_MAX_HELD = 400


def _allowed(url: str, hosts: frozenset[str]) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return url.lower().startswith("https://") and host in hosts


def sanitise(text: str, link_hosts: frozenset[str] = frozenset()) -> str:
    """Images go; a link keeps its words and loses its address unless the host is allowed; secrets go."""
    text = _TAG.sub("", text)
    text = _IMAGE.sub(lambda m: m.group(1), text)
    text = _LINK.sub(lambda m: m.group(0) if _allowed(m.group(2), link_hosts) else m.group(1), text)
    text = _BARE.sub(lambda m: m.group(0) if _allowed(m.group(0), link_hosts) else REMOVED, text)
    return SECRETS.sub(REMOVED, text)


class LeakGuard:
    """Keeps lines that must not be recited out of text that is shown as it arrives. The answer check
    finds such a line only when the answer is whole, and by then it was shown and stored (found by
    review). Here the end of the text is held back for as long as it may still become one of the lines;
    once one is whole, nothing more is shown."""

    def __init__(self, lines: list[str]) -> None:
        self._lines, self._held, self.leaked = [line for line in lines if line], "", False

    def feed(self, text: str) -> str:
        if self.leaked:
            return ""
        self._held += text
        if any(line in self._held for line in self._lines):
            self.leaked, self._held = True, ""
            return ""
        # The longest end of what is held that is the start of a line: only that much waits
        keep = 0
        for line in self._lines:
            for size in range(min(len(line) - 1, len(self._held)), keep, -1):
                if self._held.endswith(line[:size]):
                    keep = size
                    break
        ready, self._held = self._held[: len(self._held) - keep], self._held[len(self._held) - keep :]
        return ready

    def flush(self) -> str:
        ready, self._held = ("" if self.leaked else self._held), ""
        return ready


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
        # a tag that is not closed yet: all of it or none, as for a bracket
        for tag in _TAG_OPEN.finditer(buffer):
            closed = buffer.find(">", tag.end())
            if closed == -1:
                cut = min(cut, tag.start())
                break
            if tag.start() < cut:
                cut = max(cut, closed + 1)
        # a tail that may still grow into a secret (digits so far, a label without its value): back to the
        # start of its first word, and look again from there
        while tail := _OPEN_TAIL.search(buffer, 0, cut):
            cut = max(buffer.rfind(" ", 0, tail.start()), buffer.rfind("\n", 0, tail.start())) + 1
        return cut
