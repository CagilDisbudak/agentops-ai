"""Languages the dashboard offers besides English, with the name used when asking a model to write in them."""

from __future__ import annotations

LANGUAGE_NAMES: dict[str, str] = {"tr": "Turkish"}


def write_in(language: str) -> str:
    """A prompt sentence asking for output in ``language`` (empty for English or an unknown code)."""
    name = LANGUAGE_NAMES.get(language)
    if not name:
        return ""
    return (
        f"Write your answer in {name}. Keep service names, identifiers, numbers and quotations from the sources "
        "exactly as they are."
    )
