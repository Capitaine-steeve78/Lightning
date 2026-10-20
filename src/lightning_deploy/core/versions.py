"""Version identifiers used by snapshots and deployment references."""

import hashlib
import unicodedata


def version_id(version: str) -> str:
    normalized = unicodedata.normalize("NFC", version.strip()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
