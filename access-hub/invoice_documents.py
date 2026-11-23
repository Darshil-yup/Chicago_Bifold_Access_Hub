# access-hub/invoice_documents.py
"""
Where invoice PDFs are filed: the folder T_Directory names 'Invoice Documents' (the tables tool adds the row, normally
Z:\\Database\\Invoice), filed by invoice_rules.pdf_path as <customer>\\<yyyymmdd> - <invoice no> - <project>.pdf.
INVOICE_DOC_DIR_OVERRIDE wins (tests, the scratch Hub). The T_Directory read, its five-minute cache and the documented-default fallback
are the Purchasing helpers; the path-safety check is the contact documents one.
"""
from __future__ import annotations

from pathlib import Path

from purchasing_documents import _base, inside, reachable  # noqa: F401  (re-exported for invoice_routes)

PURPOSE, FALLBACK = "Invoice Documents", r"Z:\Database\Invoice"


def invoice_dir() -> Path:
    return _base(PURPOSE, "INVOICE_DOC_DIR_OVERRIDE", FALLBACK)
