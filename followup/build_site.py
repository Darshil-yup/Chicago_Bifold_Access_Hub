"""
Writes followup/site/options.json from the Hub's own answer list, so the hosted page and the
Hub can never disagree about what the buttons are or what each one does.

    python followup\build_site.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "access-hub"))

from mailer import quote_response  # noqa: E402

NOTE_PROMPTS = {
    7: "Anything you'd like to tell us? (optional)",
    8: "What has changed? Dimensions, quantities, schedule... (optional)",
}


def build() -> dict:
    options = {}
    for key, opt in quote_response.OPTIONS.items():
        kind = opt["effect"].split(":")[0]
        options[str(key)] = {
            "label": opt["label"],
            "kind": kind,
            "reasons": opt.get("reasons") or [],
            "note": bool(opt.get("note")),
            "notePrompt": NOTE_PROMPTS.get(key, "Anything else you'd like to add? (optional)"),
            "thanks": quote_response.THANKS[kind],
        }
    return {"options": options, "tokenPurpose": quote_response.TOKEN_PURPOSE}


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "site" / "options.json"
    out.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
