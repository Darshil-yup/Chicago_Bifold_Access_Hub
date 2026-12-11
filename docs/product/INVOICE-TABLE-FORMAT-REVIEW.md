# Invoice tables against the client's "Invoice Table Format" workbook

| | |
|---|---|
| **Status** | Tables aligned in 1.6.30 (additive only). The open questions in section 4 need the owner's answer before the Invoices page changes. |
| **Source** | `Invoice Table Format.xlsx` (sheets *Invoice Documents*, *Invoice Item Details*, *Shipping Package Details*, *Invoice Payment Log*) and the meeting notes of 2026-12-09 (21:40 and 22:49 IST) |
| **Code** | `access-hub/tools/add_invoice_tables_to_access.py` (also step [6l] of Upgrade-Database) |

## 1. Sheet by sheet

### Invoice Documents → `T_Invoices`

| Workbook column | In the Hub | |
|---|---|---|
| ID | `ID` | had |
| Project ID | `Inquiry_ID` | had |
| Customer ID | `Customer_ID` | **added** |
| Billing ID / Shipping ID | `BillTo_ID` / `ShipTo_ID` | had |
| Customer PO Number, Shipping Method | `Customer_PO`, `ShipVia` | had |
| Shipping Terms | `FreightTerms` | had (free text; see 4) |
| Shipping Package ID | `Shipping_Package_ID` | **added** |
| Product Type | `Product_Type` | **added** |
| Invoice Type | `InvoiceType` | had (values differ, see 4) |
| Payment Terms | `Payment_Terms_ID` → `T_PaymentTerms` | **added** |
| Project Total Amount | `Project_Total` | **added** |
| Shipping Cost | `FreightCost` | had |
| Deposit Percent | `Deposit_Percent` | **added** (the page still uses 50 %) |
| Validity, Expiry Date | `Validity`, `Expiry_Date` | **added** |
| Status | `Status` | had (values differ, see 4) |
| Invoice Number, Invoice Date | `Invoice_No`, `Invoice_Date` | had |
| Invoice Amount | `TotalDue` | had |
| Payment Date, Payment Amount, Transaction Reference | `T_InvoicePayments` (`Pay_Date`, `Amount`, `Reference`) | had, one row per payment |
| Invoice / Project Remaining Balance | worked out from the payments | not stored on purpose (a stored balance goes stale) |
| Tax Rate State / County / District, Tax-Total | `TaxState`, `TaxCounty`, `TaxDistrict`, `TaxAmount` | had |
| Credit Card Variable / Fixed / Total Fee | `CCPercent`, `CCFixed`, `CCCharge` | had |
| Allowed / Used Payment Method | `Allowed_Payment_Methods`, `Used_Payment_Method` | **added** |
| QB Invoice No. / Date | `QB_Invoice_No`, `QB_Invoice_Date` | **added** |
| Shipping Agent, Shipping Comp | `Shipping_Agent`, `Shipping_Comp` | **added** |
| Shipping Quote Amount | `Shipping_Quote_Amount` | **added** |
| Shipping Billed Amount | `FreightBilled` | had |
| Ship Date, BOL No., Tracking Number | `Ship_Date`, `BOL_No`, `Tracking_Number` | **added** |
| Send Automatic Reminder | `Send_Auto_Reminder` (Yes/No) | **added** |

### Invoice Item Details → `T_InvoiceLines`
`Document ID` = `Invoice_ID`, `Item Description` = `Description`, `Price (EA)` = `Unit_Price`, `Subtotal` = `Amount`; the table also has `Qty` and `Item_No`. Nothing to add. The workbook's note that products and parts will later be filled in
from the opening details and the parts list is a future feature, not a table change.

### Shipping Package Details → `T_ShippingPackages` (**new**)
`Inquiry_ID`, `Number`, `PackageType` (Panel, Framing, Glass, Hardware), `Length`, `Width`, `Height`, `Weight`, `FreightClass`, `Density`, `NMFC`, `SpecialService`, `DensityRoundDown`, `LengthOver96` (Yes/No),
`RoundedClass` (the sheet's second *Class* column), `Sub` (kept as the sheet has it: the sheet does not say what SUB means), plus the usual audit columns. Later features named in the sheet: getting the shipping cost from FedEx or UPS, and
generating crate labels.

### Invoice Payment Log
The sheet says it is "just a summary of Invoice Documents" (a dashboard). It is not a table: it is `T_Invoices` joined to `T_InvoicePayments`, with the days-open figure worked out as *today − invoice date* for open items.
Nothing was created for it.

### Pick-lists
| List | Where | Values |
|---|---|---|
| Payment terms | `T_PaymentTerms` (already in the client's database) | the same 20 terms as the sheet; nothing to change |
| Freight terms | `T_Freight_Terms` (already in the client's database) | the sheet adds **FOBO, FOBD, FP, FC, TPB**; they are inserted when missing. The existing `FOB` row is left alone |
| Payment methods | `T_Invoice_PaymentMethod` (new) | ACH, Check, Cash, Credit Card, Debit Card, Website |
| Product types | `T_Invoice_ProductType` (new) | Parts, Service |
| Package types | `T_Shipping_PackageType` (new) | Panel, Framing, Glass, Hardware |

The sheet also says the credit-card or payment form for the allowed payment method goes on the last page of the invoice; that is a printing change, not a table change.

## 2. How it is applied

`add_invoice_tables_to_access.py` and Upgrade-Database step [6l] do it. Safe to run twice: a `T_Invoices` made by an earlier build only gets the missing columns (every row is kept), existing lists are not re-seeded, and only
the missing freight terms are added. A backup is made first, as before.

## 3. What the Hub does with the new columns

Nothing yet. They are in the tables so the client's Access forms and reports can use them, and so the Invoices page can be moved onto them step by step without another database change. The page still reads and writes the
columns it always did, so nothing on screen changes.

## 4. Questions for the owner (differences in meaning, not in structure)

1. **Status words.** The workbook says *Paid in Full, Paid Partial, Pending, Void*; the Hub says *Draft, Issued, Paid, Void*. They do not map one to one (Draft has no counterpart, Paid Partial has none in the Hub). Which set should the page use?
2. **Invoice types.** The workbook says *Deposit, Final, Invoice, Quote*; the Hub has *Deposit, Final, Credit Card* (credit card is a payment method in the workbook, listed under *Used Payment Method*).
3. **Freight terms on the invoice.** The workbook says the Shipping Terms come from `T_Freight_Terms`; the invoice card still offers its own short list (Prepaid and Add, Collect, N/A). Switch the card to `T_Freight_Terms`?
4. **Deposit percent and validity.** The page uses a fixed 50 % deposit and no expiry. Should it read `Deposit_Percent` and `Validity` from the invoice (the sheet has 50 and 15 Days as examples)?
5. **What is SUB** in the package sheet?

## 5. From the two meetings (not table changes; recorded so they are not lost)

- Open items should show in **red** (it was green in the first version). This is the Purchase Document List and the invoice list status colour.
- A purchase document should close by itself once **every item is received** (the example given was 450 items), with a manual force-close, and partial quantities kept for open and closed items.
- Duplicate part numbers are found by the Hub but need a person's approval; the clean-up is not to be fully automatic.
- Adding or editing parts needs an admin login; the document controller may edit documents from office PCs and mobile devices.
- "Replace documents everywhere" (a global replacement across all documents) is a task for the group.
- Contact for James is to be checked (access and contact record).
- The mobile app's shared default database password was mentioned out loud in the meeting. It is not written here; change it and keep it out of notes.
