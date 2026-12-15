# Questions for Chicago BiFold

What we still need from you before the quote follow-up emails go live. Answers can be short.

## Getting quotes into the Hub
1. Which mailbox should receive a copy (BCC) of every quote email you send?
2. Does every quote email contain the inquiry number (in the subject or the attachment name)? Please send one real example. Without it we cannot match a quote to its inquiry reliably.
3. Who sends the quotes, and from which mailbox or software? Is it always the same sender?
4. When a quote is sent, who sets the inquiry to "Quote Submitted" in Access today? Should the Hub do it automatically?
5. If a quote is revised and sent again, should the follow-ups start over or carry on?

## Customer answers
6. When a customer picks "Update my quote" or "Unsubscribe", who should be told, and at which email address?
7. "Unsubscribe": stop only this quote's follow-ups, or never email that address again for any quote? Can your staff turn someone back on?

## The emails
8. Please confirm the wording of the follow-up email and the answer buttons.
9. The greeting: "Hi <contact person>" or the company name? Which field in Access do you trust to be right?
10. Which mailbox should send them, and what reply-to address? How often should reminders go, and how many at most? Is Monday to Friday, 8:00 to 17:00 Chicago time right?
11. What postal address should appear in the email footer? US law expects one on follow-up emails.
12. Is the logo and colour scheme right? Do you have product photos you want in the email?

## Going live
13. Which mailbox will send in production, and about how many follow-ups a day do you expect? Your hosting plan limits emails per hour.
14. May we start with a few inquiries, with test mode still on, and switch it off on a day we agree?
15. Can the Hub PC stay switched on during the working day? Reminders are sent from it.

## Later
16. Invoice and payment reminders: where do invoices live today, who sends the reminders, and what is the rule for when?

## Timesheet and time off (1.6.14)
17. Paid holiday: is it 8 hours for each pair of months with no time off (Jan-Feb, Mar-Apr, ...)? Should the 40-hours-a-week condition also be checked, or is "no time off taken" enough?
18. Do unused paid holiday hours carry into next year (the PTO page assumes yes, with no limit), or are they lost on 31 December?
19. Holiday pay: managers enter it on the timesheet under the job Time Off, service item "Holiday pay" (paid, 8 hours). Is that right, or should a worker be able to ask for it?
20. A week is submitted from Friday, or the last working day before it when Friday is a US federal holiday. Do you also close on other days (the day after Thanksgiving, Christmas Eve)? The owner can list them in the setting `company_holidays` (dates, comma separated).
21. Submitting a week is now final (no approval). A manager can reopen it for a correction. Is that the behaviour you want, or should a worker be able to take a submission back?
22. A worker can now **revoke approved time off** that has not been taken (only the days from today on; the hours go back to their balance and come off their timesheet; the owner gets a "Time off revoked" email). Is a notice enough, or should a manager have to agree to a revoke (for example when it is less than 48 hours before the day)?
23. If the week that holds the revoked days is already submitted, the worker must ask a manager to reopen it first. Is that right?
24. **Saved counts for review:** a worker counts on the phone with "Save for Review" and later signs in to the same app on a computer to review and submit. Should a **supervisor** also be able to review and submit another worker's saved counts, or only the worker who counted?
25. **Employee Handbook:** the owner now uploads the latest PDF on the dashboard (Timesheets > Handbook) and every employee sees it from their menu. Who should be allowed to upload it: only the dashboard owner login, or also a manager?
26. **Quote contacts with several emails:** every address on the contact gets every follow-up. Is that what you want, or should one address be the main one and the rest only copied?

## Timesheet reports, quote copies and merging (1.6.18)
27. **Active workers and projects:** people marked inactive and finished projects are now hidden from every list and report until someone ticks "Show inactive workers" / "Show all projects". A project counts as **active** when it is on the Access job list (`Q_JobList`). Is that the right meaning of active, or should it follow the project's status (for example "Complete")?
28. **The 90-day opening:** Employee hours, History and the worker's clock log open on the last 90 days. Is 90 right, or would you rather open on the current quarter or year?
29. **History:** the 5 years of timesheet lines come from the Hub's own timesheet file (the Excel workbook import), not from Access. Do you want those years written into Access too (so Access holds all of them), or is looking at them in the Hub enough?
30. **Copying a quote for another recipient:** the copy is numbered like the original with -01, -02 ... on the end and carries the same details. It needs two new columns in `T_Inquiry` (the upgrade adds them). Access cannot copy the "Product type" list (a multi-value field) by a program, so that one is filled in Access. Should a copy start with follow-up reminders switched on, or off until someone enables them?
31. **Possible duplicates:** a quote is flagged when another working quote goes to the same email address for the same job text. Is "same email + same job" the right test, or also the same company / domain?
32. **Merging test databases:** when the test file and the main database both used the same new ID for different rows, the tool leaves the main row alone and lists the clash. Is that the right default, or should the test row win for some tables?
33. **Clock log from Access:** the Hub now reads punches back from Access every minute, so a punch typed in Access shows in the Hub. If Access and the Hub disagree about a day, Access wins (a punch still waiting to be sent is left alone). Is that right?

34. **Hours typed straight into Access:** the clock log now follows Access. Timesheet **lines** still travel one way (Hub to Access); a line typed or changed directly in the Access timesheet form does not come back to the Hub's screens. Do people still enter hours in Access, and if so should the Hub also read the last few weeks back from Access (Access wins), the way it now does for clock punches?

## Invoices (from the "Invoice Table Format" workbook, your invoice workbooks and the meeting of 14 December)
We checked your project files against the meeting. Where the files already answer something, it is written as a statement: tell us only if it is wrong.
**Already built in 1.6.30 from your files (tell us if any of it is wrong):** the Invoice type; tax worked out from the three rates on the material with a typed amount winning; a deposit percent on each invoice (blank = 50); the QuickBooks breakup on the card; the workbook's columns on the card (product type, validity, expiry, payment methods, QuickBooks number and date, shipping agent, trucking company, quoted freight, ship date, BOL, tracking, automatic reminder); the payment method on each payment; the company's freight terms in the Freight terms list; packages and crates with the freight class and NMFC number worked out as your workbook does; the project specification printed on the Install Cover; a Lines report; a part finder on invoice lines; open invoices in red. Not built because it needs your answer: new status words (Q36), a Quote type (Q35), the labor line of the QuickBooks breakup, and a tracking report beyond the list export.

**Please confirm**
35. **Invoice types:** Deposit, Final, Invoice and Quote, with a separate Product Type of Parts or Service. "Normal" in the meeting is the Invoice type, and a "hardware" invoice is one for Parts (like 50720, no deposit). Credit card becomes a payment method, not a type. Right?
36. **Status words:** the workbook says Paid in Full, Paid Partial, Pending, Void (the payment log also says CLOSED and VOID). The Hub says Draft, Issued, Paid, Void. Which set should the page use? If the workbook's, should a new invoice start as Pending, and should a partly paid one show Paid Partial by itself?
37. **Deposit and final amounts:** deposit = half the project subtotal, final = subtotal minus the deposit received plus freight and tax, freight = cost plus 15%, card fee = 3.4% plus $0.30. The Hub already does this. Should the deposit percent (50) and validity (15 days) be set on each invoice, starting at those values?
38. **Freight terms:** the invoice card has its own short list (Prepaid and Add, Collect, N/A). The workbook's list is in the database (FOBO, FOBD, FP, FC, TPB and the others). Use the database list?

**Sales tax and QuickBooks**
39. **Tax rates:** your workbook has three rates per job (state 6.25, county 0.75, district 0.5 in the example, 7.5% in all). Should the Hub keep the three rates on the invoice and work out the tax itself, with a "not taxable" switch? Where do the rates come from: typed on each job, or from the customer's tax status?
40. **What is taxed:** in the workbook only the material line is taxed; the deposit, labor and freight are not. Is that always so?
41. **QuickBooks breakup:** the workbook splits each invoice into MAT-DEP, MAT-FINAL, LAB and FRT for entering in QuickBooks (and says tax is "calculated within QB"). Should the Hub show this breakup on the invoice, and keep the QuickBooks invoice number and date?
42. **The numbers from the meeting** (250, 50, 230, 650, total 665 with tax): they are not in your files. Please send the worked example: which is the material, labor, freight, tax and total? We want the page to give exactly 665.

**Payments**
43. **Allowed payment methods:** should each invoice have tick boxes for the methods the customer may use (ACH, Check, Cash, Credit Card, Debit Card, Website), and a field for the one actually used?
44. **"Deadline by Thursday":** what is due by Thursday, the payment or the document? Is it a fixed weekday or a date on each invoice?
45. **Payment log:** each payment links to the invoice and shows admin, accounting and billing addresses. Which of those should be shown on every payment?

**Shipping**
46. **Crates and parts:** your workbook gives each crate a length, width, height, weight and freight class, and each hardware part a weight and dimensions. Should the invoice card get a Packages section for the crates? Who fills it in, the office or the shop?
47. **"SUB" in the Shipping Package Details sheet:** in your Basics sheet it is the NMFC sub-number looked up from the density and the package type (for example 86700-15 FLAT GLASS CRATED). The Hub now works it out that way. Is that what SUB means?
48. **Import from the job:** when a job's data is copied into an invoice, which fields must the office be able to overwrite by hand?

**Reports and screen**
49. **Tracking report:** one list of invoice number, type, amount, date and status, with filters and an export. Anything else on it?
50. **Document list:** a report of every invoice line (description, unit price, subtotal, document ID), filtered by job, customer or date?
51. **Open invoices in red:** should every invoice that is not yet paid show in red, in the list and on the card?
