"""
The packaging scripts once held "access-hub<TAB>ools<BEL>dd_invoice_tables_to_access.py": a "\t" and an "\a" in the path had been
turned into control characters when the file was written. The packager then could not find the invoice-tables step, the client's
database upgrade stopped at step [6l] and rolled back. A control character never belongs in these scripts.
"""
from pathlib import Path

DEPLOY = Path(__file__).resolve().parent
BAD = {chr(c) for c in range(32)} - {"\n", "\r", "\t"}       # tabs are fine as indentation, not inside a path


def test_no_control_characters_in_packaging_scripts():
    for f in [*DEPLOY.rglob("*.ps1"), *DEPLOY.rglob("*.bat"), *DEPLOY.rglob("*.spec"), *(DEPLOY / "database-changes").glob("*.py")]:
        text = f.read_text(encoding="utf-8", errors="replace")
        assert not BAD & set(text), f"control character in {f.name}"
        assert "\tools" not in text, f"a tab where '\\tools' belongs in {f.name}"


def test_the_invoice_step_is_packed_from_the_real_tools_folder():
    tools = DEPLOY.parent / "access-hub" / "tools" / "add_invoice_tables_to_access.py"
    assert tools.exists()
    for f in (DEPLOY / "package-client.ps1", DEPLOY / "installer" / "package-delivery.ps1"):
        assert "access-hub" + chr(92) + "tools" in f.read_text(encoding="utf-8"), f.name
