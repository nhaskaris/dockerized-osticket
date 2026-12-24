"""XML in and out of the external API. A request becomes what the same JSON would be, in the shape osTicket's
ApiXmlDataParser accepted; a path ending in .xml or .json decides the format, else the headers do."""

import base64
import re
from html import escape
from xml.parsers import expat  # nosec B407

from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.parsers import BaseParser, JSONParser
from rest_framework.renderers import BaseRenderer, JSONRenderer

from ..i18n import N_
from ..problems import Problem

MAX_DEPTH = 10
LISTS = {"attachments", "values", "rules", "actions"}
SWITCHES = {"alert", "autorespond", "is_note", "update_existing"}
ITEMS = {"tickets": "ticket", "thread": "entry", "attachments": "file", "filters": "filter", "rules": "rule",
         "actions": "action", "lists": "list", "errors": "error", "fields": "field"}
NAME = re.compile(r"[A-Za-z_][\w.-]*")
NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


class _Node:
    def __init__(self, name: str, attrs: dict):
        self.name, self.attrs, self.children, self.text = name, attrs, [], []


def _tree(raw: bytes) -> _Node:
    top = _Node("", {})
    stack = [top]

    def start(name, attrs):
        if len(stack) > MAX_DEPTH:
            raise Problem(400, "invalid", N_("The XML could not be read"))
        node = _Node(name, attrs)
        stack[-1].children.append(node)
        stack.append(node)

    def doctype(*args):
        raise Problem(400, "invalid", N_("An XML document type declaration is not accepted"))

    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartElementHandler = start
    parser.EndElementHandler = lambda name: stack.pop()
    parser.CharacterDataHandler = lambda text: stack[-1].text.append(text)
    parser.StartDoctypeDeclHandler = doctype
    try:
        parser.Parse(raw, True)
    except (expat.ExpatError, LookupError, ValueError):
        raise Problem(400, "invalid", N_("The XML could not be read")) from None
    return top.children[0]


def _value(node: _Node):
    text = "".join(node.text).strip()
    if node.name == "message":
        kind = "text/html" if node.attrs.get("type", "").lower() == "text/html" else "text/plain"
        return f"data:{kind};base64,{base64.b64encode(text.encode()).decode()}" if text else ""
    if node.name in LISTS:
        return [_file(child) if node.name == "attachments" else _value(child) for child in node.children]
    if not node.children and (text or not node.attrs):
        return text
    return _fields(node)


def _file(node: _Node) -> dict:
    data = "".join(node.text).strip()
    if node.attrs.get("encoding", "").lower() == "base64":
        data = "".join(data.split())
    return {**node.attrs, "data": data}


def _fields(node: _Node) -> dict:
    out: dict = dict(node.attrs)
    seen: set = set()
    for child in node.children:
        value = _value(child)
        if child.name not in seen:
            out[child.name] = value
        elif isinstance(out[child.name], list) and child.name not in LISTS:
            out[child.name].append(value)
        else:
            out[child.name] = [out[child.name], value]
        seen.add(child.name)
    return out


def parse(raw: bytes) -> dict:
    data = _fields(_tree(raw))
    for name in SWITCHES & set(data):
        data[name] = str(data[name]).lower() not in ("", "0", "false")
    return data


def _element(name: str, value) -> str:
    opening = closing = name
    if not NAME.fullmatch(name):
        opening, closing = f'item name="{escape(NOT_XML.sub("", name))}"', "item"
    if value is None:
        inner = ""
    elif isinstance(value, bool):
        inner = "true" if value else "false"
    elif isinstance(value, dict):
        inner = "".join(_element(str(k), v) for k, v in value.items())
    elif isinstance(value, list | tuple):
        inner = "".join(_element(ITEMS.get(name, "item"), v) for v in value)
    else:
        inner = escape(NOT_XML.sub("", str(value)), quote=False).replace("\r", "&#13;")
    return f"<{opening}>{inner}</{closing}>"


def render(data, root: str = "response") -> bytes:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + _element(root, data)).encode()


class XMLParser(BaseParser):
    media_type = "application/xml"

    def parse(self, stream, media_type=None, parser_context=None):
        return parse(stream.read())


class TextXMLParser(XMLParser):
    media_type = "text/xml"


class XMLRenderer(BaseRenderer):
    media_type = "application/xml"
    format = "xml"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if data is None:
            return b""
        response = (renderer_context or {}).get("response")
        return render(data, "problem" if response is not None and response.status_code >= 400 else "response")


def _suffix(request) -> str:
    end = request.path.rsplit(".", 1)[-1].lower()
    return end if end in ("json", "xml") else ""


class Negotiation(DefaultContentNegotiation):
    def select_parser(self, request, parsers):
        wanted = {"json": JSONParser, "xml": XMLParser}.get(_suffix(request))
        if wanted:
            return next(p for p in parsers if type(p) is wanted)
        return super().select_parser(request, parsers)

    def select_renderer(self, request, renderers, format_suffix=None):
        wanted = {"json": JSONRenderer, "xml": XMLRenderer}.get(_suffix(request))
        if wanted:
            found = next(r for r in renderers if type(r) is wanted)
            return found, found.media_type
        return super().select_renderer(request, renderers, format_suffix)
