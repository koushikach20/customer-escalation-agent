"""Load the system prompt independently of the working directory."""

from functools import cache
from pathlib import Path


@cache
def load_parse_prompt() -> str:
    """Read the intent parser's system instructions."""
    return Path(__file__).with_name("parse_intent.md").read_text(encoding="utf-8")
