"""The invoice module's built-in rules as plain data: the starting contents of the Access rule tables (the upgrade tool seeds them once, the client edits them in Access
afterwards) and what the Hub falls back to when a table is missing or empty. Nothing here reads or writes anything."""
from __future__ import annotations

# T_Invoice_Types: (Name, Behaves_As, Pdf_Title). Behaves_As is one of the four ways an invoice is worked out: Deposit (a share of the order),
# Final (balance after earlier payments), Invoice (like a Final, no deposit before it), Quote (the project total, nothing paid against it).
TYPES = [("Deposit", "Deposit", "DEPOSIT INVOICE"), ("Final", "Final", "FINAL INVOICE"), ("Invoice", "Invoice", "INVOICE"), ("Quote", "Quote", "QUOTE")]

# T_Invoice_Statuses: (Name, Role). Role is what the status does: Pending (the only editable one), Paid Partial, Paid in Full, Void (stays void).
STATUSES = [("Pending", "Pending"), ("Paid Partial", "Paid Partial"), ("Paid in Full", "Paid in Full"), ("Void", "Void")]

# T_Invoice_StatusFlow: (From, To) - the status changes a person may make by hand.
STATUS_FLOW = [("Pending", "Paid Partial"), ("Pending", "Paid in Full"), ("Pending", "Void"), ("Paid Partial", "Pending"), ("Paid Partial", "Paid in Full"),
               ("Paid Partial", "Void"), ("Paid in Full", "Pending"), ("Paid in Full", "Paid Partial")]

# T_Freight_Generic: (From_Density, Freight_Class) - the generic class by density (workbook K57:L74).
FREIGHT_GENERIC = [[0, 500], [1, 400], [2, 300], [3, 250], [4, 200], [5, 175], [6, 150], [7, 125], [8, 110], [9, 100], [10.5, 92.5], [12, 85], [13.5, 77.5], [15, 70], [22.5, 65], [30, 60], [35, 55], [50, 50]]

# T_Freight_Class_Rows: (Density, Door_Class, Frame_Class, Glass_Over_Class, Glass_Under_Class, Door_Sub, Frame_Sub, Glass_Over_Sub, Glass_Under_Sub)
# for each whole density 0..35; a denser package uses the last row (workbook I100:Q135).
FREIGHT_ROWS = [[0, 400, 400, 500, 400, 2, 1, 2, 10], [1, 400, 300, 500, 400, 2, 2, 2, 10], [2, 400, 250, 500, 400, 2, 3, 2, 10], [3, 400, 250, 500, 400, 2, 3, 2, 10], [4, 200, 175, 300, 250, 3, 4, 3, 11], [5, 200, 175, 300, 250, 3, 4, 3, 11], [6, 200, 125, 200, 175, 3, 5, 4, 12], [7, 200, 125, 200, 175, 3, 5, 4, 12], [8, 110, 100, 125, 110, 4, 6, 5, 13], [9, 110, 100, 125, 110, 4, 6, 5, 13], [10, 110, 92.5, 125, 110, 4, 7, 5, 13], [11, 110, 92.5, 125, 110, 4, 7, 5, 13], [12, 77.5, 85, 100, 92.5, 5, 8, 6, 14], [13, 77.5, 85, 100, 92.5, 5, 8, 6, 14], [14, 77.5, 85, 100, 92.5, 5, 8, 6, 14], [15, 77.5, 70, 85, 77.5, 5, 9, 7, 15], [16, 77.5, 70, 85, 77.5, 5, 9, 7, 15], [17, 77.5, 70, 85, 77.5, 5, 9, 7, 15], [18, 77.5, 70, 85, 77.5, 5, 9, 7, 15], [19, 77.5, 70, 85, 77.5, 5, 9, 7, 15], [20, 77.5, 70, 85, 77.5, 5, 9, 7, 15], [21, 77.5, 70, 85, 77.5, 5, 9, 7, 15], [22, 77.5, 65, 70, 65, 5, 10, 8, 16], [23, 77.5, 65, 70, 65, 5, 10, 8, 16], [24, 77.5, 65, 70, 65, 5, 10, 8, 16], [25, 77.5, 65, 70, 65, 5, 10, 8, 16], [26, 77.5, 65, 70, 65, 5, 10, 8, 16], [27, 77.5, 65, 70, 65, 5, 10, 8, 16], [28, 77.5, 65, 70, 65, 5, 10, 8, 16], [29, 77.5, 65, 70, 65, 5, 10, 8, 16], [30, 77.5, 60, 70, 65, 5, 11, 8, 16], [31, 77.5, 60, 70, 65, 5, 11, 8, 16], [32, 77.5, 60, 70, 65, 5, 11, 8, 16], [33, 77.5, 60, 70, 65, 5, 11, 8, 16], [34, 77.5, 60, 70, 65, 5, 11, 8, 16], [35, 77.5, 60, 70, 65, 5, 11, 8, 16]]

# T_NMFC_Items: (Package_Type, NMFC, Description, Class_Rule). Class_Rule picks the class columns above: Door, Frame or Glass. A type with no row (Hardware)
# takes the generic class and has no NMFC text.
NMFC_ITEMS = [("Panel", "34265", "ALUMINUM DOORS NOI CRATED", "Door"), ("Framing", "13120", "ALUM EXTRUSIONS NOI CRATED", "Frame"), ("Glass", "86700", "FLAT GLASS CRATED", "Glass")]

# T_Hub_Settings rows the rules read besides the card fee, freight mark-up, number suggestion and company header (those are in invoice_rules.SETTINGS).
SETTINGS = [("invoice_default_ship_via", "Will-Call"), ("invoice_deposit_percent", "50"), ("invoice_over_length", "96"), ("invoice_extreme_length", "144"),
            ("invoice_quote_validity", "Quote validity 15 days")]

# T_Invoice_FieldHelp: Field_Key -> the text the "i" button shows.
HELP = {
 "invoice_type": "Deposit = the first bill, part of the order paid up front. Final = the balance after a deposit. Invoice = a plain bill with no deposit before it (a parts order). Quote = a price offer, not a bill.",
 "invoice_no": "The number the customer sees. It must be unique. \"Suggest number\" fills in the next one.",
 "invoice_date": "The date printed on the invoice. Days open in the Payment log are counted from it.",
 "status": "Pending = nothing paid yet. Paid Partial and Paid in Full follow the payments you record. Void cancels the invoice. Only a Pending invoice that has not been printed can be edited.",
 "ship_via": "How the goods travel (carrier or pickup). Printed on the invoice and the packing slip.",
 "freight_terms": "Who pays the freight and where ownership passes, for example FOB or Freight Prepaid.",
 "product_type": "What is being sold: Parts or Service.",
 "inquiry_id": "The job this invoice bills. Required. The job's payments and packages belong to it.",
 "bill_to_id": "The contact who is billed. Required. Type in the box to search.",
 "ship_to_id": "Where the goods go, if that is not the Bill to contact. Leave empty to use Bill to.",
 "attention": "A person at the customer the invoice is addressed to.",
 "customer_po": "The customer's own purchase order number, if they gave one.",
 "project_line1": "The project name printed under the customer. Line 1 is also used in the PDF file name.",
 "project_line2": "A second line of the project name or address, if needed.",
 "project_line3": "A third line of the project name or address, if needed.",
 "payment_terms": "When payment is due, for example Net 30.",
 "validity": "How long the invoice or quote stays valid, for example 15 Days. Empty prints 15 days.",
 "expiry_date": "The last day the quote or invoice is valid.",
 "allowed_payment_methods": "Tick every way the customer may pay. ACH and Credit Card each add their authorization form after the invoice.",
 "used_payment_method": "How the customer actually pays. Credit Card adds the card charge to the total.",
 "qb_invoice_no": "The number of the matching invoice in QuickBooks.",
 "qb_invoice_date": "The date of that QuickBooks invoice.",
 "auto_reminder": "Whether the customer should get automatic payment reminders. It is saved, but nothing sends reminders yet.",
 "shipping_agent": "The person or agent who handles the shipment.",
 "shipping_company": "The trucking company that carries the goods.",
 "shipping_quote": "The freight price the carrier quoted.",
 "ship_date": "The day the goods ship.",
 "bol_no": "The bill of lading number from the carrier.",
 "tracking_no": "The carrier's tracking number.",
 "spec_configuration": "How the door is laid out, for example 4 panels, 2 left and 2 right. Printed on the Install Cover.",
 "spec_finish": "The finish or color. Printed on the Install Cover.",
 "spec_frame": "The frame type. Printed on the Install Cover.",
 "spec_panel": "The panel type. Printed on the Install Cover.",
 "spec_sill": "The sill type. Printed on the Install Cover.",
 "spec_glass": "The glass type. Printed on the Install Cover.",
 "installed_by": "Who installs it. Printed on the Install Cover.",
 "notes": "Printed on the invoice and searchable in the list. It can still be changed after the invoice is locked.",
 "freight_cost": "What the carrier charges you for freight.",
 "freight_markup": "Percent added to the freight cost before it is billed. Empty uses the Hub setting (15).",
 "tax_state": "State sales tax in percent. State, county and district are added together.",
 "tax_county": "County sales tax in percent.",
 "tax_district": "District sales tax in percent.",
 "tax_amount": "Leave empty and the Hub works the tax out from the rates. Type an amount to override it. The tax is frozen once the invoice is printed or paid.",
 "deposit_percent": "Share of the order billed on a Deposit. Empty means 50.",
 "non_taxable": "The part of the subtotal that carries no sales tax.",
 "previous_payments": "Money already paid, for example the deposit. It is taken off the total on a Final.",
 "cc_percent": "Card fee in percent, added when the customer pays by credit card. Empty uses the Hub setting.",
 "cc_fixed": "A fixed card fee in dollars, added with the percent when paying by card.",
 "line_qty": "How many. Leave it empty and give only a price for a lump sum.",
 "line_description": "What is being sold. Printed on the invoice. Type it, or use Find a part to fill it from the parts list.",
 "line_unit_price": "The price of one. The amount is quantity times price.",
 "line_notes": "Extra text for this line.",
 "pay_date": "The day the money was received.",
 "pay_amount": "How much was received. Never enter card or bank numbers anywhere.",
 "pay_method": "How it was paid (ACH, Check, Cash, Credit Card, Debit Card, Website).",
 "pay_reference": "A check number or a short note to find the payment again. Recording a payment sets this invoice's status."
}
