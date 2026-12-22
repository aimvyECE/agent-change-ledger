"""Read-only diagnostic for a trusted local Agent Change Ledger journal."""
import argparse
import hashlib
import json
import stat
from pathlib import Path

from ledger import Conflict, digest, target

MAX_JOURNAL_BYTES = 128 * 1024 * 1024
MAX_FILE_BYTES = 1_000_000


def regular_bytes(path, limit):
    """Bound the read; reject special files rather than blocking on a FIFO."""
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise Conflict("File exceeds diagnostic size limit")
    return data


def matches(root, relative, before_hash, after_hash):
    path = target(root, relative)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        current = None
    else:
        if not stat.S_ISREG(mode):
            raise Conflict("Not a regular file")
        with path.open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            return "diverged"
        current = hashlib.sha256(data).hexdigest()
    if current == before_hash and current == after_hash:
        return "both"
    if current == before_hash:
        return "before"
    if current == after_hash:
        return "after"
    return "diverged"


def inspect_journal(root, journal):
    """Compare current bytes to the journal, without writing or recovering."""
    root = Path(root).resolve(strict=True)
    directory = root / ".ledger"
    journal = Path(journal)
    if directory.is_symlink() or not directory.is_dir():
        raise Conflict("Expected a non-symlink .ledger directory")
    if journal.is_symlink() or journal.resolve().parent != directory:
        raise Conflict("Journal must be directly inside root/.ledger")
    if not stat.S_ISREG(journal.lstat().st_mode):
        raise Conflict("Journal must be a regular file")
    record = json.loads(regular_bytes(journal, MAX_JOURNAL_BYTES))
    if not isinstance(record, dict) or record.get("version") != 1:
        raise Conflict("Expected journal version 1")
    status = record.get("status")
    if status not in ("prepared", "applied", "failed", "undone"):
        raise Conflict("Unknown journal status")
    changes = record.get("changes")
    if not isinstance(changes, list) or not 1 <= len(changes) <= 100:
        raise Conflict("Expected 1..100 changes")
    rows, seen = [], set()
    for change in changes:
        if not isinstance(change, dict):
            raise Conflict("Invalid journal entry")
        name = change.get("path")
        if not isinstance(name, str) or not name:
            raise Conflict("Expected a nonempty path")
        resolved = target(root, name).resolve()
        if resolved in seen:
            raise Conflict("Duplicate path")
        seen.add(resolved)
        if "before" not in change or "after_sha256" not in change:
            raise Conflict("Missing journal preconditions")
        before = change["before"]
        after = change["after_sha256"]
        if before is not None and not isinstance(before, str):
            raise Conflict("Expected text or null before")
        if after is not None and (
            not isinstance(after, str) or len(after) != 64
            or any(c not in "0123456789abcdef" for c in after)
        ):
            raise Conflict("Invalid after_sha256")
        before_bytes = before.encode("utf-8") if before is not None else None
        if before_bytes is not None and len(before_bytes) > MAX_FILE_BYTES:
            raise Conflict("Journal entry exceeds 1 MB")
        rows.append({"path": name, "matches": matches(root, name, digest(before_bytes), after)})
    counts = {key: sum(row["matches"] == key for row in rows)
              for key in ("before", "after", "both", "diverged")}
    return {
        "schema_version": 1,
        "recorded_status": status,
        "lock_present": (directory / "lock").exists() or (directory / "lock").is_symlink(),
        "counts": counts,
        "changes": rows,
        "recovery_performed": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("journal", type=Path)
    args = parser.parse_args()
    try:
        result = inspect_journal(args.root, args.journal)
    except (Conflict, OSError, ValueError, TypeError) as exc:
        parser.exit(2, f"Cannot inspect journal: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
