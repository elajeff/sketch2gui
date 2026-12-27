"""Read and write project files."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .models import DesignDocument

MAX_PROJECT_FILE_BYTES = 16 * 1024 * 1024


def read_project(path: Path) -> DesignDocument:
    """Read a project with a size limit before parsing its JSON contents."""
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_PROJECT_FILE_BYTES + 1)
        if len(raw) > MAX_PROJECT_FILE_BYTES:
            raise ValueError(
                f"Project file exceeds the {MAX_PROJECT_FILE_BYTES // (1024 * 1024)} MiB size limit"
            )
        return DesignDocument.from_dict(json.loads(raw.decode("utf-8")))
    except RecursionError as exc:
        raise ValueError("Project JSON is nested too deeply to open safely") from exc
    except UnicodeDecodeError as exc:
        raise ValueError("Project file must be valid UTF-8 JSON") from exc


def write_project(target: Path, document: DesignDocument) -> None:
    contents = json.dumps(document.to_dict(), indent=2, ensure_ascii=False)
    if len(contents.encode("utf-8")) > MAX_PROJECT_FILE_BYTES:
        raise ValueError("Project exceeds the 16 MiB size limit. Reduce the design before saving.")
    write_text(target, contents)


def write_text(target: Path, contents: str) -> None:
    """Write text beside its destination, then replace it only after a full write."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=target.parent,
            prefix=f".{target.name}.", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(contents)
        os.replace(temporary_path, target)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
