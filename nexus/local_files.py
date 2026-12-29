import json
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from .revisions import Document, digest

ROOT = "/sources"
MAX_FILE = 256 * 1024
ALIAS = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
KINDS = {".md": "notes", ".json": "calendar", ".ics": "calendar"}


class SourceFault(ValueError):
    pass


def distinct(pairs: list[tuple[str, Any]]) -> Document:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise SourceFault("duplicate_key")
    return data


def kind(path: str) -> str:
    return KINDS[PurePosixPath(path).suffix.lower()]


def allowed() -> dict[str, str]:
    try:
        paths = json.loads(os.getenv("NEXUS_SOURCE_FILES", "{}"), object_pairs_hook=distinct)
        if not isinstance(paths, dict) or len(paths) > 128:
            raise ValueError
        for key, path in paths.items():
            if not ALIAS.fullmatch(key) or not isinstance(path, str) or not kind(path):
                raise ValueError
            parts = path.split("/")
            path.encode("utf-8")
            if len(parts) > 8 or any(
                not p or p.startswith(".") or re.search(r"[\\:\x00-\x1f]", p) for p in parts
            ):
                raise ValueError
        if len(set(paths.values())) != len(paths):
            raise ValueError
        return paths
    except ValueError, KeyError, RecursionError:
        raise SourceFault("invalid_source_configuration") from None


def select(files: list[str], expected: str) -> dict[str, str]:
    paths = allowed()
    if (
        len(files) != len(set(files))
        or (expected == "calendar" and len(files) != 1)
        or any(key not in paths or kind(paths[key]) != expected for key in files)
    ):
        raise SourceFault("selection_denied")
    return {key: paths[key] for key in sorted(files)}


def read_file(path: str) -> str:
    if os.name != "posix" or os.open not in os.supports_dir_fd:
        raise SourceFault("mount_required")
    flags = os.O_RDONLY | vars(os)["O_NOFOLLOW"] | vars(os)["O_NONBLOCK"]
    directory = flags | vars(os)["O_DIRECTORY"]
    parts = path.split("/")
    if any(not p or p in {".", ".."} for p in parts):
        raise SourceFault("selection_denied")
    parent = os.open(ROOT, directory)
    try:
        for part in parts[:-1]:
            child = os.open(part, directory, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(parts[-1], flags, dir_fd=parent)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise SourceFault("selection_denied")
            if before.st_size > MAX_FILE:
                raise SourceFault("file_too_large")
            with open(fd, "rb", closefd=False) as handle:
                raw = handle.read(MAX_FILE + 1)
            after = os.fstat(fd)
            if len(raw) != before.st_size or before.st_mtime_ns != after.st_mtime_ns:
                raise SourceFault("source_changed")
        finally:
            os.close(fd)
    finally:
        os.close(parent)
    return raw.decode("utf-8-sig")


def instant(value: str) -> str:
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
        value,
    ):
        raise SourceFault("explicit_time_required")
    return datetime.fromisoformat(value).astimezone(UTC).isoformat().replace("+00:00", "Z")


def clean(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise SourceFault("invalid_content")
    value.encode("utf-8")
    return value.strip()


def note(key: str, raw: str) -> Document:
    lines = raw.splitlines()
    if len(lines) < 5 or lines[0].strip() != "---":
        raise SourceFault("invalid_note")
    end = 3 if lines[3].strip() == "---" else 4
    if lines[end].strip() != "---":
        raise SourceFault("invalid_note")
    fields = {}
    for line in lines[1:end]:
        name, sep, value = line.partition(":")
        if not sep or name in fields or name not in {"status", "waiting_since", "due_at"}:
            raise SourceFault("invalid_note")
        fields[name] = value
    if "waiting_since" not in fields or fields.get("status", "").strip() not in {
        "waiting",
        "done",
    }:
        raise SourceFault("invalid_note")
    return {
        "item_id": key,
        "text": clean("\n".join(lines[end + 1 :])),
        "status": fields["status"].strip(),
        "waiting_since": instant(fields["waiting_since"].strip()),
        **({"due_at": instant(fields["due_at"].strip())} if "due_at" in fields else {}),
    }


def ics(raw: str) -> list[Document]:
    lines = raw.strip().splitlines()
    if lines[:2] != ["BEGIN:VCALENDAR", "VERSION:2.0"] or lines[-1] != "END:VCALENDAR":
        raise SourceFault("invalid_calendar")
    result = []
    fields: dict[str, str] | None = None
    for line in lines[2:-1]:
        name, sep, value = line.partition(":")
        if name.split(";")[0].upper() in {"RRULE", "EXRULE", "RDATE", "EXDATE", "RECURRENCE-ID"}:
            raise SourceFault("unsupported_recurrence")
        if line == "BEGIN:VEVENT" and fields is None:
            fields = {}
        elif line == "END:VEVENT" and fields is not None:
            start = fields["DTSTART"]
            if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", start):
                raise SourceFault("explicit_utc_required")
            result.append(
                {
                    "id": fields["UID"],
                    "title": fields["SUMMARY"],
                    "starts_at": datetime.strptime(start, "%Y%m%dT%H%M%SZ").isoformat() + "Z",
                }
            )
            fields = None
        elif fields is None and name == "PRODID" and sep:
            continue
        elif (
            fields is not None
            and sep
            and name in {"UID", "SUMMARY", "DTSTART"}
            and name not in fields
            and "\\" not in value
        ):
            fields[name] = value
        else:
            raise SourceFault("unsupported_calendar_field")
    if fields is not None:
        raise SourceFault("invalid_calendar")
    return result


def events(path: str, raw: str) -> list[Document]:
    rows = (
        ics(raw) if path.lower().endswith(".ics") else json.loads(raw, object_pairs_hook=distinct)
    )
    if not isinstance(rows, list) or len(rows) > 1000:
        raise SourceFault("invalid_calendar")
    items = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "title", "starts_at"}:
            raise SourceFault("invalid_event")
        key = clean(row["id"])
        if key in items or len(key) > 256:
            raise SourceFault("invalid_event_id")
        items[key] = {
            "item_id": key,
            "title": clean(row["title"]),
            "starts_at": instant(row["starts_at"]),
        }
    return sorted(items.values(), key=lambda event: (event["starts_at"], event["item_id"]))


def collect(paths: dict[str, str], binding: str) -> list[Document]:
    if digest(paths) != binding:
        raise SourceFault("selection_changed")
    try:
        records = []
        for alias, path in paths.items():
            raw = read_file(path)
            if kind(path) == "calendar":
                return events(path, raw)
            records.append(note(alias, raw))
        return records
    except SourceFault:
        raise
    except OSError:
        raise SourceFault("file_unavailable") from None
    except KeyError, ValueError, TypeError, RecursionError, OverflowError:
        raise SourceFault("invalid_content") from None
