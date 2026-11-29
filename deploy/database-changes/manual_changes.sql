-- Chicago BiFold Hub - manual fallback for the Access database changes.
-- Prefer upgrade_database.py (it backs up, verifies and rolls back).
-- Only use this if the script cannot be run. Back up DBMS_be.accdb first,
-- close it everywhere, then run each statement separately in
-- Access: Create > Query Design > SQL View.
--
-- Each statement fails harmlessly ("already exists") if it was applied before.

-- 1. T_AppUsers
ALTER TABLE T_AppUsers ALTER COLUMN [Access] TEXT(20);
ALTER TABLE T_AppUsers ADD COLUMN PinHash TEXT(255);
ALTER TABLE T_AppUsers ADD COLUMN PinSetAt DATETIME;
ALTER TABLE T_AppUsers ADD COLUMN IsDisabled YESNO;
ALTER TABLE T_AppUsers ADD COLUMN MustChangePin YESNO;

-- 2. T_TimeSheetDetails: fractional hours, banking
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Sunday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Monday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Tuesday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Wednesday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Thursday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Friday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Saturday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Activity_Total DOUBLE;
ALTER TABLE T_TimeSheetDetails ADD COLUMN [Status] TEXT(10);
ALTER TABLE T_TimeSheetDetails ADD COLUMN Paid_Hours DOUBLE;

-- 3. T_TimeSheetClocking
ALTER TABLE T_TimeSheetClocking ALTER COLUMN Duration DOUBLE;

-- 4. T_TimeSheetList: the key cleanup CANNOT be done in plain SQL (rebuilding
--    EmpID_YY_WK needs Excel week numbering). Run upgrade_database.py for it.
--    Only once the keys are clean and unique:
-- CREATE UNIQUE INDEX idx_tsl_key ON T_TimeSheetList (EmpID_YY_WK);

-- 5. Employee contacts (skip any that already exist)
INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) VALUES ('Employee', 'Chicago BiFold', 'Chris', True);
INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) VALUES ('Employee', 'Chicago BiFold', 'Douglas', True);
INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) VALUES ('Employee', 'Chicago BiFold', 'Jesse', True);
INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) VALUES ('Employee', 'Chicago BiFold', 'Jordon', True);

-- 6. T_Inquiry: customer replies and Do Not Contact (1 = do not contact, 0 = normal)
ALTER TABLE T_Inquiry ADD COLUMN Customer_Response_A TEXT(255);
ALTER TABLE T_Inquiry ADD COLUMN Customer_Response_B TEXT(255);
ALTER TABLE T_Inquiry ADD COLUMN Customer_Response_Date DATETIME;
ALTER TABLE T_Inquiry ADD COLUMN Do_Not_Contact INTEGER;
UPDATE T_Inquiry SET Do_Not_Contact = 0 WHERE Do_Not_Contact IS NULL;
-- a quote copied for another recipient: who the copy goes to, and which quote it was copied from
ALTER TABLE T_Inquiry ADD COLUMN Recipient_Email TEXT(255);
ALTER TABLE T_Inquiry ADD COLUMN Duplicate_Of INTEGER;

-- 6. Time off: T_Timeoff_logs, its two lookup tables, and Joining Date / Probation Days on contacts.
--    (upgrade_database.py also imports the PTO Tracker history; this is the structure only.)
ALTER TABLE T_Contacts ADD COLUMN [Joining Date] DATETIME;
ALTER TABLE T_Contacts ADD COLUMN [Probation Days] INTEGER;

CREATE TABLE T_Timeoff_AbsenceType (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, AbsenceType TEXT(40) NOT NULL);
CREATE UNIQUE INDEX idx_T_Timeoff_AbsenceType_name ON T_Timeoff_AbsenceType (AbsenceType);
INSERT INTO T_Timeoff_AbsenceType (AbsenceType) VALUES ('Approved');
INSERT INTO T_Timeoff_AbsenceType (AbsenceType) VALUES ('Partial Day');

CREATE TABLE T_Timeoff_Type (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, TimeoffType TEXT(40) NOT NULL);
CREATE UNIQUE INDEX idx_T_Timeoff_Type_name ON T_Timeoff_Type (TimeoffType);
INSERT INTO T_Timeoff_Type (TimeoffType) VALUES ('PTO');
INSERT INTO T_Timeoff_Type (TimeoffType) VALUES ('Sick');
INSERT INTO T_Timeoff_Type (TimeoffType) VALUES ('Autho. Absence');
INSERT INTO T_Timeoff_Type (TimeoffType) VALUES ('Unpaid');

CREATE TABLE T_Timeoff_logs (
    ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY,
    Employee_ID INTEGER NOT NULL,
    AbsenceType_ID INTEGER,
    TimeoffType_ID INTEGER,
    Timeoff_Date DATETIME NOT NULL,
    [Hours] DOUBLE,
    Notes TEXT(255),
    DateCreated DATETIME, DateModified DATETIME,
    CreatedBy TEXT(60), ModifiedBy TEXT(60));
ALTER TABLE T_Timeoff_logs ADD CONSTRAINT fk_timeoff_employee FOREIGN KEY (Employee_ID) REFERENCES T_Contacts (ID);
ALTER TABLE T_Timeoff_logs ADD CONSTRAINT fk_timeoff_absence  FOREIGN KEY (AbsenceType_ID) REFERENCES T_Timeoff_AbsenceType (ID);
ALTER TABLE T_Timeoff_logs ADD CONSTRAINT fk_timeoff_type     FOREIGN KEY (TimeoffType_ID) REFERENCES T_Timeoff_Type (ID);

-- 7. Approval: a status (Pending / Approved / Declined) and the date it was decided, on every entry.
CREATE TABLE T_Timeoff_ApprovalStatus (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, ApprovalStatus TEXT(40) NOT NULL);
CREATE UNIQUE INDEX idx_T_Timeoff_ApprovalStatus_name ON T_Timeoff_ApprovalStatus (ApprovalStatus);
INSERT INTO T_Timeoff_ApprovalStatus (ID, ApprovalStatus) VALUES (1, 'Pending');
INSERT INTO T_Timeoff_ApprovalStatus (ID, ApprovalStatus) VALUES (2, 'Approved');
INSERT INTO T_Timeoff_ApprovalStatus (ID, ApprovalStatus) VALUES (3, 'Declined');
INSERT INTO T_Timeoff_ApprovalStatus (ID, ApprovalStatus) VALUES (4, 'Revoked');
ALTER TABLE T_Timeoff_logs ADD COLUMN ApprovalStatus_ID INTEGER;
ALTER TABLE T_Timeoff_logs ADD COLUMN ApprovalDate DATETIME;
ALTER TABLE T_Timeoff_logs ADD COLUMN Approved_by TEXT(60);
-- PTO balances and policy, kept in Access (the Hub reads them from here):
ALTER TABLE T_Timeoff_logs ADD COLUMN Request_ID INTEGER;
ALTER TABLE T_Contacts ADD COLUMN [Previous Service Years] DOUBLE;
CREATE TABLE T_Timeoff_Balances (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, Employee_ID INTEGER NOT NULL, BalanceYear INTEGER NOT NULL, Beginning_Balance DOUBLE, Hours_Worked_Before DOUBLE, Counted_From DATETIME, Ending_Balance DOUBLE, Confirmed_Date DATETIME, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Timeoff_Balances_emp_year ON T_Timeoff_Balances (Employee_ID, BalanceYear);
ALTER TABLE T_Timeoff_Balances ADD CONSTRAINT fk_balance_employee FOREIGN KEY (Employee_ID) REFERENCES T_Contacts (ID);
CREATE TABLE T_Timeoff_Policy (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, PolicyName TEXT(60) NOT NULL, PolicyValue DOUBLE, PolicyText TEXT(100), Description TEXT(255));
CREATE UNIQUE INDEX idx_T_Timeoff_Policy_name ON T_Timeoff_Policy (PolicyName);
-- Email alert rules and follow-up templates (left empty: the Hub copies the ones it uses today into them)
CREATE TABLE T_Email_AlertRules (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, EventName TEXT(60) NOT NULL, Enabled YESNO, Recipients MEMO, ViewOnlyRecipients MEMO, SendMode TEXT(20), Description TEXT(255), DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Email_AlertRules_event ON T_Email_AlertRules (EventName);
-- Quote follow-up schedules and settings (left empty: the Hub copies the ones it runs today into them; times are UTC)
CREATE TABLE T_Followup_Schedules (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, Inquiry_ID INTEGER NOT NULL, Inquiry_Number TEXT(40), Customer_ID INTEGER, Customer_Name TEXT(255), Recipient_Email TEXT(255), Frequency TEXT(20), Sender_Profile_ID INTEGER, Template_ID INTEGER, Max_Count INTEGER, Sent_Count INTEGER, First_Due DATETIME, Next_Due DATETIME, Last_Sent_At DATETIME, Status TEXT(20), Stop_Reason TEXT(255), Created_By TEXT(60), DateCreated DATETIME, DateModified DATETIME, ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Followup_Schedules_inquiry ON T_Followup_Schedules (Inquiry_ID);
CREATE TABLE T_Followup_Settings (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, SettingName TEXT(60) NOT NULL, SettingValue TEXT(255), DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Followup_Settings_name ON T_Followup_Settings (SettingName);
CREATE TABLE T_Followup_SendLog (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, Series_ID INTEGER, Inquiry_ID INTEGER, Inquiry_Number TEXT(40), Recipient_Email TEXT(255), Sender_Profile_ID INTEGER, Outbox_ID INTEGER, Due_At DATETIME, Dispatched_At DATETIME, Status TEXT(20), Error MEMO, Notes MEMO);
CREATE INDEX idx_T_Followup_SendLog_inquiry ON T_Followup_SendLog (Inquiry_ID);
-- Sending mailboxes and mail-server settings (left empty: the Hub copies the ones it uses today; passwords are never stored here)
CREATE TABLE T_Email_Mailboxes (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, Label TEXT(120), DisplayName TEXT(120), FromAddress TEXT(255), ReplyTo TEXT(255), SmtpHost TEXT(255), SmtpPort INTEGER, SmtpSecurity TEXT(20), SmtpUsername TEXT(255), DailyCap INTEGER, IsDefault YESNO, Enabled YESNO, PasswordSet YESNO, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE TABLE T_Email_Settings (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, SettingName TEXT(60) NOT NULL, SettingValue TEXT(255), DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Email_Settings_name ON T_Email_Settings (SettingName);
-- Link addresses the Hub puts in emails and QR codes (left empty: the Hub copies the ones it uses today)
CREATE TABLE T_Hub_Settings (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, SettingName TEXT(60) NOT NULL, SettingValue TEXT(255), DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Hub_Settings_name ON T_Hub_Settings (SettingName);
-- The email outbox: every email queued, sent, failed or discarded (left empty: the Hub copies its outbox up once; times are UTC)
CREATE TABLE T_Email_Outbox (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, EventName TEXT(60), ToRecipients MEMO, Subject MEMO, BodyText MEMO, BodyHtml MEMO, DedupeKey MEMO, Status TEXT(20), Attempts INTEGER, NextAttemptAt DATETIME, LastError MEMO, DateCreated DATETIME, SentAt DATETIME, SenderProfile_ID INTEGER, FromAddress TEXT(255), ReplyTo TEXT(255), CcRecipients MEMO, DateModified DATETIME);
CREATE INDEX idx_T_Email_Outbox_status ON T_Email_Outbox (Status);
-- Mailbox passwords, kept ENCRYPTED (Windows protects them for the Hub PC and account only; the plain password is never stored)
CREATE TABLE T_Email_Secrets (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, SecretKey TEXT(100) NOT NULL, SecretValue MEMO, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Email_Secrets_key ON T_Email_Secrets (SecretKey);
-- Weekly timesheet sign-off: submitted / approved / returned, and whether a past week is unlocked (times are UTC)
CREATE TABLE T_Timesheet_Weeks (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, EmployeeName TEXT(100) NOT NULL, Employee_ID INTEGER, WeekStart DATETIME NOT NULL, Status TEXT(12), Unlocked YESNO, SubmittedAt DATETIME, SubmittedBy TEXT(60), DecidedAt DATETIME, DecidedBy TEXT(60), WeekNote TEXT(255), TotalHours DOUBLE, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Timesheet_Weeks_week ON T_Timesheet_Weeks (EmployeeName, WeekStart);
-- Timesheet access levels: role defaults (the Hub loads the client's workbook into it) and per-worker changes
CREATE TABLE T_Timesheet_AccessRoles (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, RoleName TEXT(30) NOT NULL, Resource TEXT(30) NOT NULL, Permission TEXT(30) NOT NULL, AllowSelf YESNO, AllowOthers YESNO, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Timesheet_AccessRoles_key ON T_Timesheet_AccessRoles (RoleName, Resource, Permission);
CREATE TABLE T_Timesheet_AccessUsers (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, EmployeeName TEXT(100) NOT NULL, Resource TEXT(30) NOT NULL, Permission TEXT(30) NOT NULL, AllowSelf YESNO, AllowOthers YESNO, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
CREATE UNIQUE INDEX idx_T_Timesheet_AccessUsers_key ON T_Timesheet_AccessUsers (EmployeeName, Resource, Permission);
-- Contact documents: one row per file attached to a contact (the file sits in the folder T_Directory names for "Contact Doc Attachements"; FilePath is the full path)
CREATE TABLE T_ContactDocAttachments (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, Contact_ID INTEGER NOT NULL, FileName TEXT(255), FilePath TEXT(255), DateAdded DATETIME, AddedBy TEXT(255));
CREATE INDEX idx_T_ContactDocAttachments_contact ON T_ContactDocAttachments (Contact_ID);
CREATE TABLE T_Email_Templates (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, TemplateKind TEXT(40), TemplateName TEXT(120), Subject TEXT(255), BodyText MEMO, BodyHtml MEMO, IsDefault YESNO, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60));
ALTER TABLE T_Timeoff_logs ADD CONSTRAINT fk_timeoff_status FOREIGN KEY (ApprovalStatus_ID) REFERENCES T_Timeoff_ApprovalStatus (ID);
-- History already taken is Approved (the tracker has no approval dates, so ApprovalDate stays empty):
UPDATE T_Timeoff_logs SET ApprovalStatus_ID = 2 WHERE ApprovalStatus_ID IS NULL;
-- Timesheet service items the Hub's worker list offers (skip any you already have). Type: FAB / OHD / ADM / TOF.
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('Holiday pay', 'TOF');
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('Training', 'OHD');
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('Shop Work', 'OHD');
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('Miscellaneous', 'OHD');
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('CNC', 'FAB');
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('Vinyl', 'FAB');
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('Loading-Unloading', 'FAB');
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('Admin', 'ADM');
INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES ('Cold Calling', 'ADM');
