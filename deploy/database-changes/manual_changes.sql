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

-- 8. Access levels: the role names and the modules behind the ticks (left empty: the Hub fills them)
CREATE TABLE T_Access_Roles (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, RoleName TEXT(30) NOT NULL, SortOrder INTEGER);
CREATE UNIQUE INDEX idx_T_Access_Roles_name ON T_Access_Roles (RoleName);
CREATE TABLE T_Access_Modules (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, Resource TEXT(30) NOT NULL, ModuleName TEXT(60), Permission TEXT(30) NOT NULL, PermissionName TEXT(60), Scope TEXT(12), SortOrder INTEGER);
CREATE UNIQUE INDEX idx_T_Access_Modules_key ON T_Access_Modules (Resource, Permission);

-- 9. Invoice tables (money is CURRENCY: four fixed decimals, exact). Run this whole section ONCE:
--    the CREATE statements refuse a second run, but the INSERTs would add their rows twice.
CREATE TABLE T_Invoices ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Inquiry_ID] INTEGER, [InvoiceType] TEXT(20), [Invoice_No] TEXT(50), [Invoice_Date] DATETIME, [BillTo_ID] INTEGER, [ShipTo_ID] INTEGER, [Attention] TEXT(255), [ProjectLine1] TEXT(255), [ProjectLine2] TEXT(255), [ProjectLine3] TEXT(255), [Customer_PO] TEXT(255), [ShipVia] TEXT(100), [FreightTerms] TEXT(100), [Subtotal] CURRENCY, [NonTaxable] CURRENCY, [TaxState] CURRENCY, [TaxCounty] CURRENCY, [TaxDistrict] CURRENCY, [TaxAmount] CURRENCY, [FreightCost] CURRENCY, [FreightMarkup] CURRENCY, [FreightBilled] CURRENCY, [PreviousPayments] CURRENCY, [CCPercent] CURRENCY, [CCFixed] CURRENCY, [CCCharge] CURRENCY, [TotalDue] CURRENCY, [Notes] MEMO, [Status] TEXT(20), [DateCreated] DATETIME, [DateModified] DATETIME, [CreatedBy] TEXT(60), [ModifiedBy] TEXT(60), [Customer_ID] INTEGER, [Shipping_Package_ID] INTEGER, [Product_Type] TEXT(30), [Payment_Terms_ID] INTEGER, [Project_Total] CURRENCY, [Deposit_Percent] CURRENCY, [Validity] TEXT(30), [Expiry_Date] DATETIME, [Allowed_Payment_Methods] TEXT(255), [Used_Payment_Method] TEXT(30), [QB_Invoice_No] TEXT(50), [QB_Invoice_Date] DATETIME, [Shipping_Agent] TEXT(100), [Shipping_Comp] TEXT(100), [Shipping_Quote_Amount] CURRENCY, [Ship_Date] DATETIME, [BOL_No] TEXT(50), [Tracking_Number] TEXT(100), [Send_Auto_Reminder] YESNO, [Payment_Terms] TEXT(100), [Issued_On] DATETIME, [Revision] INTEGER, [Spec_Configuration] TEXT(100), [Spec_Finish] TEXT(100), [Spec_Frame_Type] TEXT(100), [Spec_Panel_Type] TEXT(100), [Spec_Sill_Type] TEXT(100), [Spec_Glass_Type] TEXT(100), [Installed_By] TEXT(100));
CREATE INDEX idx_T_Invoices_job ON T_Invoices ([Inquiry_ID]);
CREATE UNIQUE INDEX uq_T_Invoices_no ON T_Invoices ([Invoice_No]);
CREATE TABLE T_InvoiceLines ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Invoice_ID] INTEGER NOT NULL, [Item_No] INTEGER, [Qty] CURRENCY, [Description] MEMO, [Unit_Price] CURRENCY, [Amount] CURRENCY, [Notes] MEMO);
CREATE INDEX idx_T_InvoiceLines_invoice ON T_InvoiceLines ([Invoice_ID]);
CREATE TABLE T_InvoicePayments ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Inquiry_ID] INTEGER NOT NULL, [Invoice_ID] INTEGER, [Pay_Date] DATETIME, [Amount] CURRENCY, [Reference] TEXT(255), [Pay_Method] TEXT(30), [DateCreated] DATETIME, [DateModified] DATETIME, [CreatedBy] TEXT(60), [ModifiedBy] TEXT(60));
CREATE INDEX idx_T_InvoicePayments_job ON T_InvoicePayments ([Inquiry_ID]);
CREATE TABLE T_ShippingPackages ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Inquiry_ID] INTEGER, [Number] INTEGER, [PackageType] TEXT(30), [Length] CURRENCY, [Width] CURRENCY, [Height] CURRENCY, [Weight] CURRENCY, [FreightClass] TEXT(20), [Density] CURRENCY, [NMFC] TEXT(30), [SpecialService] TEXT(100), [DensityRoundDown] CURRENCY, [LengthOver96] YESNO, [RoundedClass] TEXT(20), [Sub] TEXT(30), [DateCreated] DATETIME, [DateModified] DATETIME, [CreatedBy] TEXT(60), [ModifiedBy] TEXT(60));
CREATE INDEX idx_T_ShippingPackages_job ON T_ShippingPackages ([Inquiry_ID]);
ALTER TABLE T_InvoiceLines ADD CONSTRAINT fk_invoicelines_invoice FOREIGN KEY ([Invoice_ID]) REFERENCES T_Invoices ([ID]);
ALTER TABLE T_InvoicePayments ADD CONSTRAINT fk_invoicepayments_invoice FOREIGN KEY ([Invoice_ID]) REFERENCES T_Invoices ([ID]);
-- Pick-lists for the invoice card (the client edits them in Access afterwards)
CREATE TABLE T_Invoice_ShipVia ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Name] TEXT(100));
INSERT INTO T_Invoice_ShipVia ([Name]) VALUES ('Common Carrier');
INSERT INTO T_Invoice_ShipVia ([Name]) VALUES ('FedEx Freight');
INSERT INTO T_Invoice_ShipVia ([Name]) VALUES ('Customer Pickup');
INSERT INTO T_Invoice_ShipVia ([Name]) VALUES ('Delivery');
INSERT INTO T_Invoice_ShipVia ([Name]) VALUES ('Will-Call');
INSERT INTO T_Invoice_ShipVia ([Name]) VALUES ('UPS Ground');
INSERT INTO T_Invoice_ShipVia ([Name]) VALUES ('UPS NDA');
INSERT INTO T_Invoice_ShipVia ([Name]) VALUES ('UPS 2nd Day');
CREATE TABLE T_Invoice_ShipTerms ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Name] TEXT(100));
INSERT INTO T_Invoice_ShipTerms ([Name]) VALUES ('Prepaid and Add');
INSERT INTO T_Invoice_ShipTerms ([Name]) VALUES ('Collect');
INSERT INTO T_Invoice_ShipTerms ([Name]) VALUES ('N/A');
CREATE TABLE T_Invoice_PaymentMethod ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Name] TEXT(100));
INSERT INTO T_Invoice_PaymentMethod ([Name]) VALUES ('ACH');
INSERT INTO T_Invoice_PaymentMethod ([Name]) VALUES ('Check');
INSERT INTO T_Invoice_PaymentMethod ([Name]) VALUES ('Cash');
INSERT INTO T_Invoice_PaymentMethod ([Name]) VALUES ('Credit Card');
INSERT INTO T_Invoice_PaymentMethod ([Name]) VALUES ('Debit Card');
INSERT INTO T_Invoice_PaymentMethod ([Name]) VALUES ('Website');
CREATE TABLE T_Invoice_ProductType ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Name] TEXT(100));
INSERT INTO T_Invoice_ProductType ([Name]) VALUES ('Parts');
INSERT INTO T_Invoice_ProductType ([Name]) VALUES ('Service');
-- An older invoice table that already holds rows: use the statuses of the Invoice Table Format workbook (Pending, Paid Partial, Paid in Full, Void)
UPDATE T_Invoices SET [Status] = 'Pending' WHERE [Status] = 'Draft' OR [Status] = 'Issued';
UPDATE T_Invoices SET [Status] = 'Paid in Full' WHERE [Status] = 'Paid';
CREATE TABLE T_Shipping_PackageType ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Name] TEXT(100));
INSERT INTO T_Shipping_PackageType ([Name]) VALUES ('Panel');
INSERT INTO T_Shipping_PackageType ([Name]) VALUES ('Framing');
INSERT INTO T_Shipping_PackageType ([Name]) VALUES ('Glass');
INSERT INTO T_Shipping_PackageType ([Name]) VALUES ('Hardware');
-- The rules the client edits in Access (new in 1.6.31): invoice types, statuses and status changes, freight classes, NMFC items and the help texts. Run each block only if the table is not there yet.
CREATE TABLE T_Invoice_Types ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Name] TEXT(30), [Behaves_As] TEXT(20), [Pdf_Title] TEXT(60), [Sort_Order] INTEGER);
INSERT INTO T_Invoice_Types ([Name], [Behaves_As], [Pdf_Title], [Sort_Order]) VALUES ('Deposit', 'Deposit', 'DEPOSIT INVOICE', 1);
INSERT INTO T_Invoice_Types ([Name], [Behaves_As], [Pdf_Title], [Sort_Order]) VALUES ('Final', 'Final', 'FINAL INVOICE', 2);
INSERT INTO T_Invoice_Types ([Name], [Behaves_As], [Pdf_Title], [Sort_Order]) VALUES ('Invoice', 'Invoice', 'INVOICE', 3);
INSERT INTO T_Invoice_Types ([Name], [Behaves_As], [Pdf_Title], [Sort_Order]) VALUES ('Quote', 'Quote', 'QUOTE', 4);
CREATE TABLE T_Invoice_Statuses ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Name] TEXT(30), [Role] TEXT(20), [Sort_Order] INTEGER);
INSERT INTO T_Invoice_Statuses ([Name], [Role], [Sort_Order]) VALUES ('Pending', 'Pending', 1);
INSERT INTO T_Invoice_Statuses ([Name], [Role], [Sort_Order]) VALUES ('Paid Partial', 'Paid Partial', 2);
INSERT INTO T_Invoice_Statuses ([Name], [Role], [Sort_Order]) VALUES ('Paid in Full', 'Paid in Full', 3);
INSERT INTO T_Invoice_Statuses ([Name], [Role], [Sort_Order]) VALUES ('Void', 'Void', 4);
CREATE TABLE T_Invoice_StatusFlow ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [From_Status] TEXT(30), [To_Status] TEXT(30));
INSERT INTO T_Invoice_StatusFlow ([From_Status], [To_Status]) VALUES ('Pending', 'Paid Partial');
INSERT INTO T_Invoice_StatusFlow ([From_Status], [To_Status]) VALUES ('Pending', 'Paid in Full');
INSERT INTO T_Invoice_StatusFlow ([From_Status], [To_Status]) VALUES ('Pending', 'Void');
INSERT INTO T_Invoice_StatusFlow ([From_Status], [To_Status]) VALUES ('Paid Partial', 'Pending');
INSERT INTO T_Invoice_StatusFlow ([From_Status], [To_Status]) VALUES ('Paid Partial', 'Paid in Full');
INSERT INTO T_Invoice_StatusFlow ([From_Status], [To_Status]) VALUES ('Paid Partial', 'Void');
INSERT INTO T_Invoice_StatusFlow ([From_Status], [To_Status]) VALUES ('Paid in Full', 'Pending');
INSERT INTO T_Invoice_StatusFlow ([From_Status], [To_Status]) VALUES ('Paid in Full', 'Paid Partial');
CREATE TABLE T_Freight_Generic ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [From_Density] DOUBLE, [Freight_Class] DOUBLE);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (0, 500);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (1, 400);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (2, 300);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (3, 250);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (4, 200);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (5, 175);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (6, 150);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (7, 125);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (8, 110);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (9, 100);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (10.5, 92.5);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (12, 85);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (13.5, 77.5);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (15, 70);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (22.5, 65);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (30, 60);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (35, 55);
INSERT INTO T_Freight_Generic ([From_Density], [Freight_Class]) VALUES (50, 50);
CREATE TABLE T_Freight_Class_Rows ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Density] INTEGER, [Door_Class] DOUBLE, [Frame_Class] DOUBLE, [Glass_Over_Class] DOUBLE, [Glass_Under_Class] DOUBLE, [Door_Sub] INTEGER, [Frame_Sub] INTEGER, [Glass_Over_Sub] INTEGER, [Glass_Under_Sub] INTEGER);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (0, 400, 400, 500, 400, 2, 1, 2, 10);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (1, 400, 300, 500, 400, 2, 2, 2, 10);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (2, 400, 250, 500, 400, 2, 3, 2, 10);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (3, 400, 250, 500, 400, 2, 3, 2, 10);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (4, 200, 175, 300, 250, 3, 4, 3, 11);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (5, 200, 175, 300, 250, 3, 4, 3, 11);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (6, 200, 125, 200, 175, 3, 5, 4, 12);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (7, 200, 125, 200, 175, 3, 5, 4, 12);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (8, 110, 100, 125, 110, 4, 6, 5, 13);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (9, 110, 100, 125, 110, 4, 6, 5, 13);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (10, 110, 92.5, 125, 110, 4, 7, 5, 13);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (11, 110, 92.5, 125, 110, 4, 7, 5, 13);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (12, 77.5, 85, 100, 92.5, 5, 8, 6, 14);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (13, 77.5, 85, 100, 92.5, 5, 8, 6, 14);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (14, 77.5, 85, 100, 92.5, 5, 8, 6, 14);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (15, 77.5, 70, 85, 77.5, 5, 9, 7, 15);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (16, 77.5, 70, 85, 77.5, 5, 9, 7, 15);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (17, 77.5, 70, 85, 77.5, 5, 9, 7, 15);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (18, 77.5, 70, 85, 77.5, 5, 9, 7, 15);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (19, 77.5, 70, 85, 77.5, 5, 9, 7, 15);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (20, 77.5, 70, 85, 77.5, 5, 9, 7, 15);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (21, 77.5, 70, 85, 77.5, 5, 9, 7, 15);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (22, 77.5, 65, 70, 65, 5, 10, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (23, 77.5, 65, 70, 65, 5, 10, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (24, 77.5, 65, 70, 65, 5, 10, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (25, 77.5, 65, 70, 65, 5, 10, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (26, 77.5, 65, 70, 65, 5, 10, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (27, 77.5, 65, 70, 65, 5, 10, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (28, 77.5, 65, 70, 65, 5, 10, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (29, 77.5, 65, 70, 65, 5, 10, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (30, 77.5, 60, 70, 65, 5, 11, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (31, 77.5, 60, 70, 65, 5, 11, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (32, 77.5, 60, 70, 65, 5, 11, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (33, 77.5, 60, 70, 65, 5, 11, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (34, 77.5, 60, 70, 65, 5, 11, 8, 16);
INSERT INTO T_Freight_Class_Rows ([Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], [Glass_Under_Sub]) VALUES (35, 77.5, 60, 70, 65, 5, 11, 8, 16);
CREATE TABLE T_NMFC_Items ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Package_Type] TEXT(30), [NMFC] TEXT(20), [Description] TEXT(100), [Class_Rule] TEXT(10));
INSERT INTO T_NMFC_Items ([Package_Type], [NMFC], [Description], [Class_Rule]) VALUES ('Panel', '34265', 'ALUMINUM DOORS NOI CRATED', 'Door');
INSERT INTO T_NMFC_Items ([Package_Type], [NMFC], [Description], [Class_Rule]) VALUES ('Framing', '13120', 'ALUM EXTRUSIONS NOI CRATED', 'Frame');
INSERT INTO T_NMFC_Items ([Package_Type], [NMFC], [Description], [Class_Rule]) VALUES ('Glass', '86700', 'FLAT GLASS CRATED', 'Glass');
CREATE TABLE T_Invoice_FieldHelp ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Field_Key] TEXT(40), [Help_Text] MEMO);
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('allowed_payment_methods', 'Tick every way the customer may pay. ACH and Credit Card each add their authorization form after the invoice.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('attention', 'A person at the customer the invoice is addressed to.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('auto_reminder', 'Whether the customer should get automatic payment reminders. It is saved, but nothing sends reminders yet.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('bill_to_id', 'The contact who is billed. Required. Type in the box to search.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('bol_no', 'The bill of lading number from the carrier.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('cc_fixed', 'A fixed card fee in dollars, added with the percent when paying by card.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('cc_percent', 'Card fee in percent, added when the customer pays by credit card. Empty uses the Hub setting.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('customer_po', 'The customer''s own purchase order number, if they gave one.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('deposit_percent', 'Share of the order billed on a Deposit. Empty means 50.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('expiry_date', 'The last day the quote or invoice is valid.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('freight_cost', 'What the carrier charges you for freight.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('freight_markup', 'Percent added to the freight cost before it is billed. Empty uses the Hub setting (15).');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('freight_terms', 'Who pays the freight and where ownership passes, for example FOB or Freight Prepaid.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('inquiry_id', 'The job this invoice bills. Required. The job''s payments and packages belong to it.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('installed_by', 'Who installs it. Printed on the Install Cover.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('invoice_date', 'The date printed on the invoice. Days open in the Payment log are counted from it.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('invoice_no', 'The number the customer sees. It must be unique. "Suggest number" fills in the next one.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('invoice_type', 'Deposit = the first bill, part of the order paid up front. Final = the balance after a deposit. Invoice = a plain bill with no deposit before it (a parts order). Quote = a price offer, not a bill.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('line_description', 'What is being sold. Printed on the invoice. Type it, or use Find a part to fill it from the parts list.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('line_notes', 'Extra text for this line.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('line_qty', 'How many. Leave it empty and give only a price for a lump sum.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('line_unit_price', 'The price of one. The amount is quantity times price.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('non_taxable', 'The part of the subtotal that carries no sales tax.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('notes', 'Printed on the invoice and searchable in the list. It can still be changed after the invoice is locked.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('pay_amount', 'How much was received. Never enter card or bank numbers anywhere.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('pay_date', 'The day the money was received.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('pay_method', 'How it was paid (ACH, Check, Cash, Credit Card, Debit Card, Website).');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('pay_reference', 'A check number or a short note to find the payment again. Recording a payment sets this invoice''s status.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('payment_terms', 'When payment is due, for example Net 30.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('previous_payments', 'Money already paid, for example the deposit. It is taken off the total on a Final.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('product_type', 'What is being sold: Parts or Service.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('project_line1', 'The project name printed under the customer. Line 1 is also used in the PDF file name.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('project_line2', 'A second line of the project name or address, if needed.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('project_line3', 'A third line of the project name or address, if needed.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('qb_invoice_date', 'The date of that QuickBooks invoice.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('qb_invoice_no', 'The number of the matching invoice in QuickBooks.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('ship_date', 'The day the goods ship.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('ship_to_id', 'Where the goods go, if that is not the Bill to contact. Leave empty to use Bill to.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('ship_via', 'How the goods travel (carrier or pickup). Printed on the invoice and the packing slip.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('shipping_agent', 'The person or agent who handles the shipment.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('shipping_company', 'The trucking company that carries the goods.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('shipping_quote', 'The freight price the carrier quoted.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('spec_configuration', 'How the door is laid out, for example 4 panels, 2 left and 2 right. Printed on the Install Cover.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('spec_finish', 'The finish or color. Printed on the Install Cover.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('spec_frame', 'The frame type. Printed on the Install Cover.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('spec_glass', 'The glass type. Printed on the Install Cover.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('spec_panel', 'The panel type. Printed on the Install Cover.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('spec_sill', 'The sill type. Printed on the Install Cover.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('status', 'Pending = nothing paid yet. Paid Partial and Paid in Full follow the payments you record. Void cancels the invoice. Only a Pending invoice that has not been printed can be edited.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('tax_amount', 'Leave empty and the Hub works the tax out from the rates. Type an amount to override it. The tax is frozen once the invoice is printed or paid.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('tax_county', 'County sales tax in percent.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('tax_district', 'District sales tax in percent.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('tax_state', 'State sales tax in percent. State, county and district are added together.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('tracking_no', 'The carrier''s tracking number.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('used_payment_method', 'How the customer actually pays. Credit Card adds the card charge to the total.');
INSERT INTO T_Invoice_FieldHelp ([Field_Key], [Help_Text]) VALUES ('validity', 'How long the invoice or quote stays valid, for example 15 Days. Empty prints 15 days.');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_default_ship_via', 'Will-Call', Now(), 'manual_changes.sql');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_deposit_percent', '50', Now(), 'manual_changes.sql');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_over_length', '96', Now(), 'manual_changes.sql');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_extreme_length', '144', Now(), 'manual_changes.sql');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_quote_validity', 'Quote validity 15 days', Now(), 'manual_changes.sql');
-- Freight terms from the workbook (skip any T_Freight_Terms already lists; skip all of these if the table is not in your database)
INSERT INTO T_Freight_Terms ([IncoTerms], [Description]) VALUES ('FOBO', 'Free On Board Origin');
INSERT INTO T_Freight_Terms ([IncoTerms], [Description]) VALUES ('FOBD', 'Free On Board Destination');
INSERT INTO T_Freight_Terms ([IncoTerms], [Description]) VALUES ('FP', 'Freight Prepaid');
INSERT INTO T_Freight_Terms ([IncoTerms], [Description]) VALUES ('FC', 'Freight Collect');
INSERT INTO T_Freight_Terms ([IncoTerms], [Description]) VALUES ('TPB', 'Third-Party Billing');
-- Where invoice PDFs are filed, and the invoice settings (skip any you already have)
INSERT INTO T_Directory ([Purpose], [Path]) VALUES ('Invoice Documents', 'Z:\Database\Invoice');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_cc_percent', '3.4', Now(), 'manual_changes.sql');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_cc_fixed', '0.30', Now(), 'manual_changes.sql');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_freight_markup', '15', Now(), 'manual_changes.sql');
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_suggest_number', 'on', Now(), 'manual_changes.sql');
-- the header text keeps the two characters \n between lines, exactly as written here
INSERT INTO T_Hub_Settings ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES ('invoice_company_header', 'Chicago BiFold\n2640 Condit St. - Highland, IN 46322\n(708) 532-4365 - www.chicagobifold.com\nFax (219) 315-0196 - info@chicagobifold.com', Now(), 'manual_changes.sql');

-- 10. Version marker: run LAST, once everything above worked
CREATE TABLE T_HubSchema (SchemaVersion INTEGER, AppliedOn DATETIME, AppliedBy TEXT(60), Remarks TEXT(255));
INSERT INTO T_HubSchema (SchemaVersion, AppliedOn, AppliedBy, Remarks) VALUES (11, Now(), 'manual_changes.sql', 'Hub schema upgrade');
