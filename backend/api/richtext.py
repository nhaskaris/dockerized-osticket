"""Rich-text bodies (the editor's HTML) are cleaned on the way in, with an allowlist: osTicket's Format::sanitize()."""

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


def clean(html: str) -> str:
    return nh3.clean(
        html, tags=TAGS, attributes=ATTRIBUTES, url_schemes=SCHEMES, filter_style_properties=STYLES,
        link_rel="noopener noreferrer", strip_comments=True,
    )


def is_blank(html: str) -> bool:
    """True when nothing but tags and white space is left (an empty paragraph)."""
    return not nh3.clean(html, tags=set()).replace("&nbsp;", " ").strip()
