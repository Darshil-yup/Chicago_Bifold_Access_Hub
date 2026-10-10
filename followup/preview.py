"""
Write followup/preview.html: the follow-up email with sample data, so you can open it in a
browser after editing email_layout.html.   python followup\preview.py
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "access-hub"))

from mailer import followup_email, reminder_store  # noqa: E402

context = {
    "customer_name": "Alex Customer", "inquiry_number": "2026-1008-01",
    "project_name": "Lakeview Residence", "sender_name": "Chicago BiFold",
}
body = reminder_store.render_template_tokens(reminder_store.DEFAULT_FOLLOWUP_TEMPLATE["body_text"], context)
_, page = followup_email.build(
    body, context, base_url="https://followup.example.com", inquiry_id=1, subject="Follow-up: Quote #2026-1008-01"
)
logo = followup_email.logo_path()
page = page.replace("cid:cb-logo", logo.as_uri() if logo else "")
out = HERE / "preview.html"
out.write_text(page, encoding="utf-8")
print("Wrote", out)
