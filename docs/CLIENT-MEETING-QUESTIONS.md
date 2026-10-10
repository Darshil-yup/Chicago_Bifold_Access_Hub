# Questions for the client meeting

Ordered by how much they block the work. The first three groups decide what gets built next.

## 1. Getting quotes into the Hub (BCC flow)
1. Which mailbox should receive the BCC of every quote email (a new one such as quotes@, or an existing one)?
2. Does the quote email always contain the inquiry number (subject or attachment name)? Show a real example. Without it the Hub cannot match a quote to an inquiry reliably.
3. Who sends the quote today, and from which software or mailbox? Is it always the same sender?
4. When a quote is sent, who sets the inquiry to "Quote Submitted" in Access today? Should the Hub do it automatically when the BCC arrives?
5. What about a quote that is revised and re-sent: restart the follow-ups or continue the same ones?

## 2. Customer answers and where they are stored
6. Access has no field for the reason a quote was lost. Is the client happy to add one (for example "Lost reason" and "Lost to"), or should the Hub keep the answers on its own screen?
7. Should "Project is on hold / cancelled" change the inquiry status in Access (status 10, "Project Cancelled")?
8. Who should be told when a customer answers, especially "Quote needs to be revised" and "Please do not follow up again"? Which email address?
9. "Unsubscribe": stop only this inquiry's follow-ups, or never email this customer's address again for any quote? Can staff re-enable someone?

## 3. Making the link reachable from the internet
10. Who manages the chicagobifold.com domain (SiteGround)? Can we add a subdomain such as followup.chicagobifold.com?
11. Is the client OK with a small free tunnel program (Cloudflare Tunnel) running on the Hub PC? Alternative: a page hosted on the SiteGround site.
12. Can the Hub PC be on and online all day (reminders and customer answers need it)?

## 4. The emails themselves
13. Approve the wording of the follow-up (the 9 options in the company template).
14. Greeting: "Hi <contact person>" or the company name? Which field does the client trust to be right?
15. Who is the sender: the company mailbox, each salesperson's own mailbox, or both? Reply-to address?
16. Reminder rhythm: weekly, bi-weekly, monthly? A maximum number of reminders? Sending window Monday to Friday, 8:00 to 17:00 Chicago: correct?
17. The US law (CAN-SPAM) expects the company's postal address in the footer of marketing-style emails. What address should go there?
18. Branding: is the logo and the red/navy colour scheme right? Any product photos for a banner? Any wording for the signature?

## 5. Sending limits and go-live
19. Which mailbox sends in production: hr@chicagobifold.com through mail.chicagobifold.com, or a Google account with an App Password? (SiteGround GrowBig has hourly sending limits; roughly how many follow-ups a day are expected?)
20. Pilot first: start with a few inquiries, with test mode still redirecting to one person, then switch it off on an agreed day?

## 6. Hub setup and data
21. Confirm the Hub reads the latest Access database, not the "Test Database" copy.
22. "The Rustic Grandscape": is it released in Access (project status), so it reaches workers' timesheets? Who releases new projects, and is that the right moment for it to appear?
23. Is `Q_JobList` really the list the workers should book time to (released projects plus Administrative, Overhead, Time Off)?
24. Best day and time to install the update (v1.3.1), and who is on site to confirm it started?

## 7. Later
25. Invoice and payment reminders (Phase 3): where do invoices live today (Access table, accounting software)? Who sends them, and what is the rule for when?
