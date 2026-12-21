import re


def format_phone(value: str | None) -> str:
    """Format::phone(): seven digits as 555-1234, ten as (555) 123-4567; anything else is kept as typed."""
    value = value or ""
    digits = re.sub(r"[^0-9]", "", value)
    if len(digits) == 7:
        return f"{digits[:3]}-{digits[3:]}"
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return value
