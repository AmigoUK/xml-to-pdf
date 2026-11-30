"""
xml_rewrite.py
==============
Write a copy of an invoice XML in which a few line-item values are replaced
and every other byte is exactly what the supplier sent.

The copy is imported by a program with an inflexible parser, so the file is
never re-serialised: xml.etree would drop comments, rename namespace prefixes
to ns0: and rewrite the declaration, any of which can make a valid file one
the importer refuses. Instead the byte span of each value is located in the
original and only those spans are substituted.
"""

from __future__ import annotations

import codecs
import os
import re
import uuid
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
from dataclasses import dataclass
from xml.sax.saxutils import escape

from naming import NameAllocator
from xml_parser import _DOCTYPE, _strip_namespaces


class RewriteError(ValueError):
    """The converted file cannot be produced safely; nothing was written."""


@dataclass(frozen=True)
class Change:
    """Replace the text of <tag> in the item at *item_index*.

    *old* is the value the user was shown. It is checked against the file at
    write time, so a file that changed on disk in between is never rewritten
    from stale positions.
    """
    item_index: int
    tag: str
    old: str
    new: str


# ── Encoding ──────────────────────────────────────────────────────

_DECLARED_ENCODING = re.compile(
    rb"""^\s*<\?xml\s[^>]*?encoding\s*=\s*["']([A-Za-z0-9._\-]+)["']""")


def _detect_encoding(data: bytes) -> tuple[str, str]:
    """Return (codec for the element content, name to show the user).

    The codec never emits a byte-order mark: the spans being replaced sit in
    the middle of the file.
    """
    if data.startswith(codecs.BOM_UTF16_LE) or data[:4] == b"<\x00?\x00":
        return "utf-16-le", "UTF-16"
    if data.startswith(codecs.BOM_UTF16_BE) or data[:4] == b"\x00<\x00?":
        return "utf-16-be", "UTF-16"
    match = _DECLARED_ENCODING.match(data[3:] if data.startswith(codecs.BOM_UTF8) else data)
    name = match.group(1).decode("ascii") if match else "utf-8"
    try:
        codecs.lookup(name)
    except LookupError:
        raise RewriteError(f"The document declares an unknown encoding: {name}") from None
    return name, name


def _refuse_doctype(data: bytes, codec: str) -> None:
    """Same rule as xml_parser.parse_invoice_tree, for the same reason."""
    head = data[:8192]
    if codec.startswith("utf-16"):
        head = head.decode(codec, "replace").encode("utf-8")
    if _DOCTYPE.search(head):
        raise ValueError(
            "The document carries a DOCTYPE declaration (DTD/ENTITY) and was "
            "refused. Invoices need no DTD, and entity declarations can be "
            "malicious.")


# ── Locating values ───────────────────────────────────────────────

@dataclass
class _Span:
    start: int                     # "<" of the start tag
    content_start: int | None = None
    end: int | None = None         # "<" of the end tag
    has_children: bool = False


def _element_spans(data: bytes) -> list[_Span]:
    """Byte offsets of every element, in document (start-tag) order.

    expat reports where each event begins in the bytes it was fed. The start
    of an element's content is therefore the position of the first event after
    its start tag, whatever that is — text, a comment, a child, or its own end
    tag. Searching for ">" instead would have to understand the encoding and
    quoted attribute values.
    """
    parser = expat.ParserCreate()
    spans: list[_Span] = []
    stack: list[_Span] = []
    pending: list[_Span] = []

    def mark() -> None:
        if pending:
            pending.pop().content_start = parser.CurrentByteIndex

    def start(_name, _attrs) -> None:
        mark()
        if stack:
            stack[-1].has_children = True
        span = _Span(parser.CurrentByteIndex)
        spans.append(span)
        stack.append(span)
        pending.append(span)

    def end(_name) -> None:
        mark()
        stack.pop().end = parser.CurrentByteIndex

    def other(*_args) -> None:
        mark()

    def doctype(*_args) -> None:
        raise ValueError("The document carries a DOCTYPE declaration and was refused.")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = other
    parser.CommentHandler = other
    parser.ProcessingInstructionHandler = other
    parser.StartCdataSectionHandler = other
    parser.StartDoctypeDeclHandler = doctype
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise RewriteError(f"The XML could not be parsed: {exc}") from None
    return spans


class _Located:
    """One document: its bytes, its tree, and the span of every element."""

    def __init__(self, data: bytes, item_xpath: str):
        self.data = data
        self.codec, self.encoding_name = _detect_encoding(data)
        _refuse_doctype(data, self.codec)
        spans = _element_spans(data)
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise RewriteError(f"The XML could not be parsed: {exc}") from None
        self.elements = list(root.iter())
        if len(self.elements) != len(spans):
            raise RewriteError("The document's elements could not be located reliably.")
        self._span_of = {id(el): span for el, span in zip(self.elements, spans)}
        # Stripped after pairing, exactly as the reader does, so the XPath and
        # tag lookups below find the element InvoiceData read (invariant 2).
        _strip_namespaces(root)
        self.items = root.findall(item_xpath)

    def field(self, item_index: int, tag: str):
        """The element and span of <tag> in an item, or (None, None)."""
        if not 0 <= item_index < len(self.items):
            return None, None
        el = self.items[item_index].find(tag)
        if el is None:
            return None, None
        return el, self._span_of[id(el)]

    def raw(self, span: _Span) -> str:
        return self.data[span.content_start:span.end].decode(self.codec)


_CDATA_OPEN, _CDATA_CLOSE = "<![CDATA[", "]]>"


def _split(raw: str) -> tuple[str, str, str]:
    """Leading whitespace, body, trailing whitespace."""
    body = raw.strip()
    if not body:
        return "", "", raw
    lead = raw[:len(raw) - len(raw.lstrip())]
    return lead, body, raw[len(lead) + len(body):]


def _is_cdata(body: str) -> bool:
    return (body.startswith(_CDATA_OPEN) and body.endswith(_CDATA_CLOSE)
            and body.count(_CDATA_OPEN) == 1)


def _problem(doc: _Located, item_index: int, tag: str) -> str:
    """Why the value cannot be substituted safely, or "" when it can."""
    el, span = doc.field(item_index, tag)
    if el is None:
        return f"<{tag}> is missing from this line"
    if span.has_children:
        return f"<{tag}> contains other elements"
    # expat reports the end of <tag/> just past the tag, so an empty tag looks
    # like an element with empty content — except there is no end tag to write
    # in front of. Only a self-closing tag can end in "/>".
    if (span.content_start == span.end
            and doc.data[:span.end].endswith("/>".encode(doc.codec))):
        return f"<{tag}/> is written as an empty tag"
    _lead, body, _trail = _split(doc.raw(span))
    if "<" in body and not _is_cdata(body):
        return f"<{tag}> contains markup besides its value"
    return ""


def unwritable_reason(xml_path: str, item_xpath: str, item_index: int, tag: str) -> str:
    """Why this value cannot be replaced in place, or "" when it can."""
    with open(xml_path, "rb") as f:
        return _problem(_Located(f.read(), item_xpath), item_index, tag)


def unwritable_reasons(xml_path: str, item_xpath: str,
                       fields: list[tuple[int, str]]) -> dict[tuple[int, str], str]:
    """unwritable_reason for many (item_index, tag) pairs with one parse."""
    with open(xml_path, "rb") as f:
        doc = _Located(f.read(), item_xpath)
    return {(index, tag): _problem(doc, index, tag) for index, tag in fields}


# ── Rewriting ─────────────────────────────────────────────────────

def _replacements(doc: _Located, changes: list[Change]) -> list[tuple[_Span, bytes]]:
    seen: set[tuple[int, str]] = set()
    out: list[tuple[_Span, bytes]] = []
    for change in changes:
        where = f"line {change.item_index + 1}, <{change.tag}>"
        if (change.item_index, change.tag) in seen:
            raise RewriteError(f"{where} would be changed twice.")
        seen.add((change.item_index, change.tag))

        problem = _problem(doc, change.item_index, change.tag)
        if problem:
            raise RewriteError(f"Line {change.item_index + 1} cannot be rewritten: {problem}.")
        el, span = doc.field(change.item_index, change.tag)
        if (el.text or "").strip() != change.old:
            raise RewriteError(
                f"The file changed since it was read: {where} is now "
                f"{(el.text or '').strip()!r}, not {change.old!r}. Reload the invoice.")

        lead, body, trail = _split(doc.raw(span))
        if _is_cdata(body):
            if _CDATA_CLOSE in change.new:
                raise RewriteError(f"{change.new!r} cannot be written into a CDATA section.")
            new_body = _CDATA_OPEN + change.new + _CDATA_CLOSE
        else:
            new_body = escape(change.new)
        try:
            encoded = (lead + new_body + trail).encode(doc.codec)
        except UnicodeEncodeError:
            raise RewriteError(
                f"{change.new!r} cannot be written in the document's encoding "
                f"({doc.encoding_name}).") from None
        out.append((span, encoded))
    return out


def rewrite_bytes(data: bytes, item_xpath: str, changes: list[Change]) -> bytes:
    """Return *data* with each change applied and nothing else touched."""
    doc = _Located(data, item_xpath)
    # Back to front, so the offsets of the spans still to do stay valid.
    for span, encoded in sorted(_replacements(doc, changes),
                                key=lambda pair: pair[0].content_start, reverse=True):
        data = data[:span.content_start] + encoded + data[span.end:]
    return data


def _outside(doc: _Located, changes: list[Change]) -> list[bytes]:
    """The document's bytes with the changed values cut out."""
    spans = sorted((doc.field(c.item_index, c.tag)[1] for c in changes),
                   key=lambda s: s.content_start)
    pieces, position = [], 0
    for span in spans:
        pieces.append(doc.data[position:span.content_start])
        position = span.end
    pieces.append(doc.data[position:])
    return pieces


def _self_check(data: bytes, result: bytes, item_xpath: str, changes: list[Change]) -> None:
    """Prove the result differs from the input in the chosen values and nowhere else.

    Independent of how the substitution was done: both files are parsed again
    and compared element by element, then byte by byte around the values.
    """
    before, after = _Located(data, item_xpath), _Located(result, item_xpath)
    if len(before.elements) != len(after.elements):
        raise RewriteError("Self-check failed: the element count changed.")

    expected = {}
    for change in changes:
        el, _span = after.field(change.item_index, change.tag)
        if el is None:
            raise RewriteError("Self-check failed: a converted value went missing.")
        expected[id(el)] = change.new.strip()

    for old, new in zip(before.elements, after.elements):
        same_shell = (old.tag == new.tag and old.attrib == new.attrib
                      and old.tail == new.tail)
        if id(new) in expected:
            same_text = (new.text or "").strip() == expected[id(new)]
        else:
            same_text = old.text == new.text
        if not (same_shell and same_text):
            raise RewriteError(f"Self-check failed at <{new.tag}>; nothing was written.")

    if _outside(before, changes) != _outside(after, changes):
        raise RewriteError("Self-check failed: bytes outside the converted values changed.")


def _same_file(a: str, b: str) -> bool:
    if os.path.exists(a) and os.path.exists(b):
        return os.path.samefile(a, b)
    norm = lambda p: os.path.normcase(os.path.realpath(p))  # noqa: E731
    return norm(a) == norm(b)


def write_converted(xml_path: str, output_path: str, item_xpath: str,
                    changes: list[Change]) -> None:
    """Write the converted copy of *xml_path* to *output_path*.

    The file appears under its final name only after the self-check passed:
    it is written to a temporary name in the same folder and renamed.
    """
    if not changes:
        raise RewriteError("There is nothing to convert.")
    if _same_file(xml_path, output_path):
        raise RewriteError("The converted file cannot replace the original invoice; "
                           "choose another name.")
    with open(xml_path, "rb") as f:
        data = f.read()
    result = rewrite_bytes(data, item_xpath, changes)
    _self_check(data, result, item_xpath, changes)

    write_atomically(output_path, result)


def write_atomically(path: str, data: bytes) -> None:
    """Write *data* under a temporary name beside *path*, then rename it.

    The temporary file is opened normally rather than with tempfile.mkstemp:
    mkstemp creates it 0600 and the rename keeps that, so the converted
    invoice could not be read by an importer running as another user.
    """
    folder = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(folder, f".tmp-{os.getpid()}-{uuid.uuid4().hex}")
    try:
        with open(tmp, "xb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def suggest_output_path(xml_path: str) -> str:
    """``<name>_converted.xml`` beside the source, never an existing file."""
    folder = os.path.dirname(os.path.abspath(xml_path))
    stem = os.path.splitext(os.path.basename(xml_path))[0] + "_converted"
    return os.path.join(folder, NameAllocator(folder).allocate(stem, ".xml"))
