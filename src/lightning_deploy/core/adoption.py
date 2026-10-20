"""Adoption guard for pre-existing target directories."""

from __future__ import annotations


def adoption_required(manifest_exists: bool, target_entries: int) -> bool:
    """Return whether an explicit --adopt confirmation is required."""
    return not manifest_exists and target_entries > 0
