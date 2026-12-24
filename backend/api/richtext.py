import html as entities
import re

import nh3

TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "code", "col", "colgroup", "dd", "del", "div", "dl", "dt", "em",
    "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "ins", "li", "ol", "p", "pre", "s", "small", "span", "strike",
    "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul", "font", "center",
}
ATTRIBUTES = {
    "*": {"style", "class", "dir", "lang", "title"},
    "a": {"href", "name", "target"},
    "img": {"src", "alt", "width", "height"},
    "td": {"colspan", "rowspan", "align", "valign"},
    "th": {"colspan", "rowspan", "align", "valign"},
    "table": {"border", "cellpadding", "cellspacing", "width"},
    "font": {"color", "face", "size"},
    "col": {"span", "width"},
}
SCHEMES = {"http", "https", "mailto", "tel", "cid"}
# Only these style properties survive: layout and text formatting, nothing that loads a resource or positions the
# element over the page.
STYLES = {
    "color", "background-color", "font-family", "font-size", "font-style", "font-weight", "text-align",
    "text-decoration", "margin", "margin-left", "margin-right", "margin-top", "margin-bottom", "padding",
    "border", "border-collapse", "width", "height", "white-space", "line-height", "list-style-type", "vertical-align",
}


FRAME = {"src", "width", "height", "frameborder", "allowfullscreen", "allow"}
FRAMES = re.compile(r'<iframe((?:\s+[\w-]+="[^"]*")*)>.*?</iframe>', re.DOTALL)


def video_domains() -> list[str]:
    """The sites a text may embed a frame from: Settings, "Embedded Domain Whitelist"."""
    from osticket.models import Config

    value = Config.objects.filter(namespace="core", key="embedded_domain_whitelist").values_list("value", flat=True).first()
    listed = (d.strip().lower() for d in entities.unescape(value or "").split(","))
    return [d for d in listed if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", d)]


def clean(html: str) -> str:
    domains = video_domains() if "<iframe" in html.lower() else []
    tags, attributes, keep = TAGS, ATTRIBUTES, None
    if domains:
        tags, attributes = TAGS | {"iframe"}, {**ATTRIBUTES, "iframe": FRAME}
        allowed = re.compile(rf"(https?:)?//(www\.)?({'|'.join(map(re.escape, domains))})([?/#][^@]*)?", re.IGNORECASE)

        def keep(tag, name, value):
            if tag == "iframe" and name == "src" and not allowed.fullmatch(value):
                return None
            if tag == "iframe" and name == "allow" and value != "fullscreen":
                return None
            return value

    out = nh3.clean(
        html, tags=tags, attributes=attributes, url_schemes=SCHEMES, filter_style_properties=STYLES,
        link_rel="noopener noreferrer", strip_comments=True, attribute_filter=keep,
    )
    return FRAMES.sub(lambda m: f"<iframe{m[1]}></iframe>" if ' src="' in m[1] else "", out) if domains else out


def is_blank(html: str) -> bool:
    if nh3.clean(html, tags=set()).replace("&nbsp;", " ").strip():
        return False
    return "<iframe" not in html.lower() or "<iframe" not in clean(html)
