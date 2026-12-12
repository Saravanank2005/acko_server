"""B1 document matrix and the missing-documents check (DOC-1)."""
from __future__ import annotations

REQUIRED_DOCUMENTS: dict[str, list[str]] = {
    "accident": ["RC", "DRIVING_LICENCE", "REPAIR_ESTIMATE", "PHOTOS"],
    "theft": ["RC", "DRIVING_LICENCE", "FIR", "BOTH_KEYS"],
    "flood": ["RC", "PHOTOS", "REPAIR_ESTIMATE"],
    "glass": ["RC", "PHOTOS", "REPAIR_ESTIMATE"],
}

KNOWN_TYPES = set(REQUIRED_DOCUMENTS)


def missing_documents(claim_type: str, submitted: list[str]) -> list[str]:
    """Set difference in the official matrix's order; extras are ignored,
    duplicates in `submitted` are harmless, tokens compared exactly (AMBIG-05)."""
    required = REQUIRED_DOCUMENTS.get(claim_type, [])
    have = set(submitted or [])
    return [doc for doc in required if doc not in have]
