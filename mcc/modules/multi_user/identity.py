"""Resolve platform-specific sender IDs to canonical user keys."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class UserContext:
    """Resolved user identity for data isolation."""

    canonical_id: str
    platform: str
    raw_sender_id: str
    session_id: str = ""
    display_name: str = ""


class UserIdentityService:
    """
    Multi-user data isolation.

    When disabled (default for personal use): uses raw sender_id.
    When enabled: uses ``{platform}:{sender_id}`` as canonical key.
    """

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled

    def resolve(
        self,
        platform: str,
        sender_id: str,
        session_id: str = "",
        display_name: str = "",
    ) -> UserContext:
        platform = (platform or "unknown").strip().lower()
        sender_id = str(sender_id or "anonymous").strip()

        if self.enabled:
            canonical = f"{platform}:{sender_id}"
        else:
            canonical = sender_id

        return UserContext(
            canonical_id=canonical,
            platform=platform,
            raw_sender_id=sender_id,
            session_id=session_id or "",
            display_name=display_name or "",
        )

    def parse_canonical(self, canonical_id: str) -> tuple[Optional[str], str]:
        """Split canonical ID back to (platform, sender_id). Returns (None, id) if not composite."""
        if self.enabled and ":" in canonical_id:
            platform, _, sender = canonical_id.partition(":")
            return platform, sender
        return None, canonical_id
