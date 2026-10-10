# Chicago BiFold Access Hub: go-live checklist

For: Chicago BiFold (owner and office) with Darshil Amalkar.
Purpose: switch on the quote follow-up emails and the new timesheet and clock features safely, in order, with a way back at every step.

Tick each box when done. **Who** says who does it: **CBF** = Chicago BiFold, **DA** = Darshil, **Both** = together.

---

## Part 1. Decisions and information we need from you (before install day)

Nothing is installed or switched on until these are answered. They are the open questions from the meeting; the full wording is in `CLIENT-MEETING-QUESTIONS.md`.

| ☐ | Who | What we need | Why |
|---|---|---|---|
| ☐ | CBF | **Which mailbox sends the quote follow-ups.** The company mailbox (for example `quotes@` or `hr@chicagobifold.com`), or a Google account. Its address, mail server name, port, and a password (a Google account needs an "App Password"). | Customers see this as the sender. |
| ☐ | CBF | **Who gets told when a customer answers**, especially "Quote needs to be revised" and "Please do not follow up again". We have noted Sunil. Confirm the address. | An email goes to that person for every customer answer. |
| ☐ | CBF | **Approve the follow-up wording** and the nine answer buttons. | It is the company's voice. |
| ☐ | CBF | **Postal address for the email footer** (US law, CAN-SPAM). | Required in business email. |
| ☐ | CBF | **Reminder rhythm**: weekly, every two weeks, or monthly, and the maximum number of reminders per quote. Sending window is Monday to Friday, 8:00 to 17:00 Chicago time: correct? | Sets how often a customer is contacted. |
| ☐ | CBF | **"Please do not follow up again"**: stop only that quote, or never email that address again for any quote? | Decides how unsubscribing works. |
| ☐ | CBF | **A revised quote that is re-sent**: start the reminders again, or continue the old ones? | |
| ☐ | CBF | **Confirm the Hub reads the live database** on the Z: drive, not the "Test Database" copy. | We must never test on live customers by accident. |
| ☐ | CBF | **Is "The Rustic Grandscape" released in Access** so it appears in workers' timesheets? Who releases new projects? | Workers can only book time to released projects. |
| ☐ | CBF | **Best day and time to install the update**, and who will be on site. | The Hub is stopped for a few minutes. |
| ☐ | Both | **Which of the Access clock tables is the right one**, if clock punches should be filed in Access. | Avoids filing punches in the wrong table. |

---

## Part 2. Before install day (Darshil)

| ☐ | Who | Task |
|---|---|---|
| ☐ | DA | Build the update and **test it in a sandbox first** (not on the live PC). |
| ☐ | DA | Make sure the **hosted follow-up page** is live and answers a test click (Part 4). |
| ☐ | DA | Print or send this checklist to the person who will be on site. |

---

## Part 3. Install day

Pick a quiet moment when no one is saving timesheets. Allow about 30 minutes.

| ☐ | Who | Step | How you know it worked |
|---|---|---|---|
| ☐ | CBF | **Close Access on every PC** that has the database open. | No `.laccdb` lock file beside `DBMS_be.accdb` on the Z: drive. |
| ☐ | DA | **Back up first.** Copy `DBMS_be.accdb` to a dated copy, and copy the folder `C:\ProgramData\Chicago BiFold Access Hub\` (it holds timesheet PINs and settings). | Both copies exist and open. |
| ☐ | DA | Run the **Hub update**. Accept the **Access database upgrade** when it is offered (preview first, then apply). | Setup reports "nothing left to do". A new `DBMS_be.backup-…` file appears beside the database. |
| ☐ | DA | **Add the follow-up link settings** to `hub.env` (two lines, supplied separately, not by email): `FOLLOWUP_SECRET` and `FOLLOWUP_PULL_KEY`. Restart the Hub service. | Hub console, **Users** tab, under "Customer follow-up page address": "Hosted page link OK". |
| ☐ | DA | In the Hub console (**Users** tab) set **Customer follow-up page address** to `https://chicago-bifold-followup.netlify.app` (or the company's own address, Part 4). | The message under the address says the link is OK. |
| ☐ | Both | Open the Hub console from **another PC** and from a **phone on the shop Wi-Fi**. | Console loads; worker app signs in. |
| ☐ | Both | **Quick checks:** a worker saves a timesheet; clock in and out; the Quotes page shows quotes and a "Live" time. | Each works with no error message. |

**Way back:** if anything looks wrong, stop the Hub service, restore the dated copy of `DBMS_be.accdb` (or the `backup-…` file the upgrade made) and the ProgramData copy, start the service. Nothing customers see is switched on yet at this point.

---

## Part 4. The customer follow-up page

Customers click an answer button in the email. The page opens on the hosted address. **The Hub PC is never opened to the internet.** The Hub collects the answers itself, about once a minute.

| ☐ | Who | Task |
|---|---|---|
| ☐ | DA | Hosted page is live at `chicago-bifold-followup.netlify.app` and shows the Chicago BiFold look on a phone and a computer. |
| ☐ | DA | A test link opens, a test answer is accepted, and it appears in the Hub (the quote's reminder panel). |
| ☐ | CBF | **Optional, recommended:** give the page a company address such as `followup.chicagobifold.com`. Whoever manages the domain (SiteGround) adds one record DA will provide. Then DA changes the address in the Hub console. Emails sent before the change keep working only while the old address stays live. |
| ☐ | DA | An expired or damaged link shows a clear message and a phone number, not an error. |

---

## Part 5. Email setup (still safe: nothing goes to customers yet)

On the Hub console, **Email** tab.

| ☐ | Who | Step |
|---|---|---|
| ☐ | DA | Add the sending mailbox (server, port, security, username, password, From address). The password is stored encrypted and never shown again. |
| ☐ | DA | Turn on **Test mode** and enter one internal address in **Send everything to**. While it is on, every email goes only to that address and a banner shows at the top of the tab. |
| ☐ | DA | Press **Send test email**. It arrives, from the right sender, with the logo. |
| ☐ | DA | Set the alert for "customer answered a quote" to the address chosen in Part 1. |
| ☐ | CBF | Read the follow-up wording and the email layout once on a phone. Approve or ask for changes. |
| ☐ | DA | Turn **email sending on**. (With Test mode still on, customers still receive nothing.) |

---

## Part 6. Pilot: a few real quotes, still in test mode

| ☐ | Who | Step | Expected result |
|---|---|---|---|
| ☐ | Both | On the **Quotes** page choose **3 to 5 quotes** (checkboxes), press **Enable reminders**. Quotes with no customer email are skipped and listed. | The Quote Follow-up Engine counts show the new schedules. |
| ☐ | DA | Press **Resume All Reminders** (the master switch). | It changes to "Pause All Reminders". |
| ☐ | Both | Wait for the next send time, or use **Send now** on one quote. | The email arrives at the test address, not the customer. |
| ☐ | Both | Click each kind of answer in the test email: a "remind me" answer, "on hold", "bought elsewhere" with a reason, "needs revision", and "do not follow up again". | Each is recorded; reminders stop, pause or reschedule as described; the staff alert email arrives. |
| ☐ | Both | Check a quote that **leaves "Quote Submitted"** in Access (change one test quote's status). | Its reminders stop. |
| ☐ | CBF | Review everything that was sent. | Wording, sender, signature and footer are right. |

Do **not** continue to Part 7 until every row above is ticked.

---

## Part 7. Go live

| ☐ | Who | Step |
|---|---|---|
| ☐ | Both | Agree the date and time. Prefer a Monday morning so the office can react to replies. |
| ☐ | DA | **Turn Test mode off** (clear "Send everything to" and save). The banner disappears. |
| ☐ | Both | Enable reminders for the **first batch only** (for example 20 recent quotes), not all 2,000. |
| ☐ | Both | Watch the first sends arrive. The **Outbox** on the Email tab shows sent, failed and queued. |
| ☐ | DA | Increase the batch once the first one is clean (the SiteGround sending limit is hourly, so do not enable everything at once). |

---

## Part 8. The first two weeks

| ☐ | Who | Check | How often |
|---|---|---|---|
| ☐ | CBF | Read customer answers (the alert emails and each quote's reminder panel). Reply to anyone who asked for a revised quote. | Daily |
| ☐ | DA | Email **Outbox**: nothing stuck as failed. A "Hosted page link problem" message on the **Users** tab (under the follow-up page address) is the first sign the page cannot be reached. | Daily |
| ☐ | DA | The Hub PC is on and online during the working day (reminders and answers need it). | Daily |
| ☐ | Both | Complaints, bounces or unsubscribes: the address is on the Do Not Contact list and gets no more email. | Weekly |
| ☐ | DA | Backup of `hub.env` and `timesheet.db` (they are not part of the nightly backup by default). | Weekly |

---

## If something goes wrong

| Problem | Do this |
|---|---|
| Emails going out that should not | On the Quotes page press **Pause All Reminders**. Then switch **email sending** off on the Email tab. Both take effect at once. |
| A customer wants no more email | On the quote, stop its reminders. Add the address to the Do Not Contact list. |
| Customer says the link does not work | Check the page address in the Hub console and the message under it. The customer can call (708) 532-4365; the team can record the answer by hand. |
| Hub will not start after the update | Restore the dated backup (Part 3, "Way back") and call Darshil. |
| Timesheet or clock problem | Workers can keep working: saves are queued and filed in Access when it is available. Check **Queue** on the Hub console for rows marked *needs review*. |

---

## Sign-off

| | Name | Date |
|---|---|---|
| Chicago BiFold approves go-live | | |
| Darshil Amalkar confirms the checks above | | |
