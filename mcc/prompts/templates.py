"""Prompt block definitions for middleware injection."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PromptBlock:
    """A structured prompt fragment for AstrBot injection."""

    channel: str  # "context" | "system" | "user"
    tag: str
    content: str

    def to_extra_user_part(self) -> str:
        return self.content
