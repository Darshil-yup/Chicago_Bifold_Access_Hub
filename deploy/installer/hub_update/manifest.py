from __future__ import annotations
import json
from dataclasses import dataclass, field
from hub_update import __schema__

PRODUCT_ID = "chicago-bifold-hub"
_ACTIONS = {
    "webroot": {"replace-tree"},
    "resources": {"merge-tree"},
    "exe": {"replace-file"},
    "vendor": {"replace-file"},
    "migrations": {"run"},
}
_NEEDS_TARGET = {"exe", "vendor"}


class ManifestError(Exception):
    pass


@dataclass
class Component:
    type: str
    action: str
    sha256: str
    target: str | None = None


@dataclass
class Manifest:
    schema: int
    product: str
    version: str
    min_version: str
    description: str
    created: str
    components: list[Component] = field(default_factory=list)


def load_and_validate(text: str) -> Manifest:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"manifest is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestError("manifest must be a JSON object")
    if raw.get("schema") != __schema__:
        raise ManifestError(f"unsupported schema {raw.get('schema')!r}; this updater is schema {__schema__}")
    if raw.get("product") != PRODUCT_ID:
        raise ManifestError(f"manifest product {raw.get('product')!r} is not {PRODUCT_ID!r}")
    for key in ("version", "min_version"):
        if not isinstance(raw.get(key), str):
            raise ManifestError(f"manifest.{key} must be a string")
    comps_raw = raw.get("components")
    if not isinstance(comps_raw, list) or not comps_raw:
        raise ManifestError("manifest.components must be a non-empty list")
    comps: list[Component] = []
    for c in comps_raw:
        t, a = c.get("type"), c.get("action")
        if t not in _ACTIONS:
            raise ManifestError(f"unknown component type {t!r}")
        if a not in _ACTIONS[t]:
            raise ManifestError(f"component {t!r} does not allow action {a!r}")
        if not isinstance(c.get("sha256"), str) or not c["sha256"]:
            raise ManifestError(f"component {t!r} missing sha256")
        target = c.get("target")
        if t in _NEEDS_TARGET and not target:
            raise ManifestError(f"component {t!r} requires a target filename")
        comps.append(Component(type=t, action=a, sha256=c["sha256"], target=target))
    return Manifest(
        schema=raw["schema"], product=raw["product"], version=raw["version"],
        min_version=raw["min_version"], description=raw.get("description", ""),
        created=raw.get("created", ""), components=comps,
    )
