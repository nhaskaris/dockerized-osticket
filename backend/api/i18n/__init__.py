"""Languages: which ones the help desk offers, and which one a request gets."""


def N_(text: str) -> str:
    """Marks a text that is translated later, so that the translation check collects it (dev/i18n.py)."""
    return text
