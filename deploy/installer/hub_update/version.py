from __future__ import annotations
from pathlib import Path


def parse_version(s: str) -> tuple[int, int, int]:
    parts = s.strip().split(".")
    if len(parts) != 3:
        raise ValueError(f"expected major.minor.patch, got {s!r}")
    try:
        a, b, c = (int(p) for p in parts)
    except ValueError as exc:
        raise ValueError(f"non-numeric version component in {s!r}") from exc
    return (a, b, c)


def compare(a: str, b: str) -> int:
    pa, pb = parse_version(a), parse_version(b)
    return (pa > pb) - (pa < pb)


def read_installed(version_file: Path) -> str:
    if not version_file.exists():
        return "0.0.0"
    # utf-8-sig so a BOM-prefixed VERSION (e.g. written by PowerShell's
    # Set-Content -Encoding utf8) is read without a stray U+FEFF that would
    # break parse_version.
    return version_file.read_text(encoding="utf-8-sig").strip() or "0.0.0"


def write_installed(version_file: Path, version: str) -> None:
    parse_version(version)  # validate before writing
    version_file.write_text(version + "\n", encoding="utf-8")
