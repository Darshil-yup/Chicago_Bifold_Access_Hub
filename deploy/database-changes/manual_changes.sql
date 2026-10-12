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
