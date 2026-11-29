from __future__ import annotations
import importlib.util
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Ledger:
    path: Path
    installed_version: str = "0.0.0"
    applied: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, path: Path) -> "Ledger":
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls(path, raw.get("installed_version", "0.0.0"), set(raw.get("applied", [])))
        return cls(path)

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(
            {"installed_version": self.installed_version, "applied": sorted(self.applied)},
            indent=2), encoding="utf-8")

    def record(self, migration_id: str) -> None:
        self.applied.add(migration_id)
        self._flush()

    def set_version(self, version: str) -> None:
        self.installed_version = version
        self._flush()


def _run_sql(sql_file: Path, db_paths: dict[str, str]) -> None:
    conn = sqlite3.connect(db_paths["queue"])
    try:
        conn.executescript(sql_file.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()


def _run_py(py_file: Path, db_paths: dict[str, str]) -> None:
    spec = importlib.util.spec_from_file_location(py_file.stem, py_file)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    if not hasattr(mod, "apply"):
        raise RuntimeError(f"migration {py_file.name} has no apply(db_paths) function")
    mod.apply(db_paths)


def run_migrations(migrations_dir: Path, ledger: Ledger, db_paths: dict[str, str]) -> list[str]:
    if not migrations_dir.exists():
        return []
    files = sorted(
        p for p in migrations_dir.iterdir()
        if p.suffix in (".sql", ".py") and not p.name.startswith("__"))
    applied: list[str] = []
    for f in files:
        mid = f.stem
        if mid in ledger.applied:
            continue
        if f.suffix == ".sql":
            _run_sql(f, db_paths)
        else:
            _run_py(f, db_paths)
        ledger.record(mid)  # only after success
        applied.append(mid)
    return applied
