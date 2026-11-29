# Invoice tables: one-time step before using the Invoices page

The Hub's **Invoices** page keeps every invoice in your Access database. Access has no invoice tables yet, so they are added once with
the small tool in this folder, `add_invoice_tables_to_access.py`. Until then the Invoices page says the tables are missing and nothing
can be saved there; everything else in the Hub works as before.

## What the tool adds

| Added | What it holds |
|---|---|
| `T_Invoices` | One row per invoice (deposit, final or credit card): job, invoice number and date, bill-to, ship-to, amounts, status |
| `T_InvoiceLines` | The lines of each invoice: quantity, description, unit price, amount |
| `T_InvoicePayments` | Payments received for a job: date, amount, reference. **Never card numbers or bank details.** |
| `T_Invoice_ShipVia`, `T_Invoice_ShipTerms` | The pick-lists behind the card's Ship via and Freight terms boxes, filled once with the values from the client's workbook (8 carriers, 3 freight terms). Edit them in Access; the Hub reads them every minute. The boxes still accept other typed text. |
| `T_Directory` row "Invoice Documents" | Where the invoice PDFs are filed: `Z:\Database\Invoice` (change the path in `T_Directory` if you want another folder) |
| `T_Hub_Settings` rows | `invoice_cc_percent` = 3.4, `invoice_cc_fixed` = 0.30 (card fee), `invoice_freight_markup` = 15, `invoice_suggest_number` = on, `invoice_company_header` (the address block printed on invoices; `\n` starts a new line) |

Nothing that already exists is changed. Running the tool a second time changes nothing.

## How to run it

**Normally you do nothing extra.** The Database Changes tool (`Upgrade-Database.exe`, which Setup offers) now has a step "Invoice tables" that
adds all of the above, with its usual backup, preview and automatic undo. No Python is needed on the PC.

Only if you must run the small script by itself (it does the same work):

1. Close Access on **every** PC and stop the Hub (the script refuses to run while anyone has the database open).
2. On a PC with Python 3, `pyodbc` and the Access driver, open a Command Prompt in this folder and run, with your real back-end path:

   ```
   python add_invoice_tables_to_access.py --be "Z:\Database\DBMS_be.accdb"
   ```

   If `python` is not found, try `py -3` instead of `python`.
3. The script first copies the database to `DBMS_be.backup-<date-time>-invoices.accdb` next to it, then lists each table, folder row and
   setting it adds. The last line says `Done: ...`.
4. Start the Hub again. Within a minute the Invoices page works.

## If something goes wrong

* "shows the database is open" / "could not be opened on its own": someone still has Access open, or the Hub is running. Close it and
  run the tool again.
* "Could not finish": nothing is lost. Close everything, copy the backup file back over `DBMS_be.accdb`, and send the message to support.
* Exit code 0 means everything is in place; 1 means it could not run.

## Changing the settings later

Open `T_Hub_Settings` in Access and change the value: for example `invoice_cc_percent` = 3.5 for a 3.5 % card fee, or
`invoice_suggest_number` = off to stop the Hub suggesting the next invoice number. The Hub picks the change up within a minute; invoices
already made keep the rate they were made with.
