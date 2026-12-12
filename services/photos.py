"""Photo storage: random server-generated names on disk, served by DB id only.

The upload dir lives next to the backend; DB rows reference stored names and
the client never supplies filesystem paths (path-traversal safe by design).
"""
from __future__ import annotations

import uuid
from pathlib import Path

UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"


def store(upload_dir: Path, claim_id: str, data: bytes, extension: str) -> str:
    """Write the file first; the caller persists the DB row in the same
    transaction, so a DB failure can leave an orphan file but never a dangling row."""
    stored_name = f"{uuid.uuid4().hex}{extension}"
    folder = upload_dir / claim_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / stored_name).write_bytes(data)
    return stored_name


def path_for(upload_dir: Path, claim_id: str, stored_name: str) -> Path:
    return upload_dir / claim_id / Path(stored_name).name  # basename guard, defence in depth
