"""Shared hashing, JSON serialization and temporary files for atomic publication"""

import json
import hashlib

from pathlib    import Path
from contextlib import contextmanager
from tempfile   import NamedTemporaryFile


def sha256(path: Path) -> str:
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def json_text(payload: dict) -> str:
    """Serialize JSON with Unicode, two-space indentation and a final newline"""

    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_json(payload: dict, destination: Path) -> None:
    with staged_path(destination) as temporary:
        temporary.write_text(
            json_text(payload), encoding="utf-8",
        )

        temporary.replace(destination)


@contextmanager
def staged_path(destination: Path):
    """Stage beside the destination to allow an atomic replacement"""

    destination = Path(destination)

    destination.parent.mkdir(parents=True, exist_ok=True)

    with NamedTemporaryFile(
        dir   =    destination.parent ,
        prefix=f".{destination.name}.",
        suffix=".tmp",
        delete=False ,
    ) as stream:
        temporary = Path(stream.name)

    try:
        yield temporary
    finally:
        temporary.unlink(missing_ok=True)
