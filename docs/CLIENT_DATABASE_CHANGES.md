# Access database changes required for the Hub

> **Easiest way:** run `upgrade_database.bat` in this folder. It makes a backup, applies every change below, verifies the result and rolls back automatically if anything fails. The steps below are what it does, for reference or manual use.

Applies to: `DBMS_be.accdb` (the backend file).

**Before you start**
- Make a backup copy of `DBMS_be.accdb`.
- Close the database on every PC, and ask everyone to close it. The changes below cannot be made while the file is open.
- Run each statement in Access: **Create > Query Design > SQL View**, paste it, then **Run**. Run them one at a time.

None of these changes remove any of your existing data, except the small cleanup in section 4.

---

## 1. `T_AppUsers` (worker app logins)

The role name `Shop_Superviser` does not fit in the current 10-character `Access` column, and the app now stores PINs securely.

```sql
ALTER TABLE T_AppUsers ALTER COLUMN [Access] TEXT(20);
ALTER TABLE T_AppUsers ADD COLUMN PinHash TEXT(255);
ALTER TABLE T_AppUsers ADD COLUMN PinSetAt DATETIME;
ALTER TABLE T_AppUsers ADD COLUMN IsDisabled YESNO;
ALTER TABLE T_AppUsers ADD COLUMN MustChangePin YESNO;
```

**Users:** we will send you the list of users and roles to add (Frank, James, Emmanual, Darshil, Ninja, plus updates to the roles on the existing users). PINs are set from the Hub, so nothing needs to be typed into these new columns.

## 2. `T_TimeSheetDetails` (hours can now be fractional, e.g. 7.5)

Today these columns are whole numbers, so 7.5 hours would silently be stored as 7 or 8.

```sql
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
```

`Status` holds Bank or Pay (banked hours). `Paid_Hours` is the hours paid out when banked hours are recalled.

## 3. `T_TimeSheetClocking`

```sql
ALTER TABLE T_TimeSheetClocking ALTER COLUMN Duration DOUBLE;
```

## 4. `T_TimeSheetList` (one row per person per week)

The Hub files each employee-week under a unique key, `EmpID_YY_WK` (for example `2043_26_40` is employee 2043, year 26, week 40). Right now this table has:
- 60 rows with an empty key
- a few duplicate keys (for example `2045_23_7` appears 5 times)

Rebuilding the keys and removing duplicates needs a small script, not one SQL line. **We will send you a ready-made cleanup tool, or you can send us the database and we will do it.** It does the following:
- rebuilds the key on 39 rows that have an employee and a week start date
- deletes 1 completely empty row
- removes 44 duplicate rows (the lowest ID is kept)
- leaves 20 partly-filled rows alone for you to review

After the cleanup, add the uniqueness rule:

```sql
CREATE UNIQUE INDEX idx_tsl_key ON T_TimeSheetList (EmpID_YY_WK);
```

## 5. `T_Contacts`: four new employees

Four timesheet workers have no employee record in your contact list. Please add them (or tell us if they already exist under another name):

| Contact Type | Company | First Name | Last Name | Active |
|---|---|---|---|---|
| Employee | Chicago BiFold | Chris | (please provide) | Yes |
| Employee | Chicago BiFold | Douglas | (please provide) | Yes |
| Employee | Chicago BiFold | Jesse | (please provide) | Yes |
| Employee | Chicago BiFold | Jordon | (please provide) | Yes |

Please send us the ID that Access assigns to each one, so we can link them.

**Also confirm** that Emanuel Ivy (ID 4438) and Caleb (ID 4044) are the same Emanuel and Caleb who use the timesheet.

---

## What the Hub will write from now on

The Hub writes timesheets and clock punches into Access as they happen. Please do not delete or restructure these tables:
- `T_TimeSheetList`
- `T_TimeSheetDetails`
- `T_TimeSheetClocking`
- `T_EmployeeClocking`

Notes on how the Hub uses them:
- Hub-filed clock rows in `T_EmployeeClocking` use your existing format (time of day, and worked time as a fraction of a day), so your existing forms keep working.
- If a job or a service item used on a timesheet does not exist yet, the Hub adds it automatically (as a Job-Location contact or a service item).

## Easier option

If you would rather not run these yourself, send us the current `DBMS_be.accdb`. We apply all of the above to a copy and return it ready to use, with your data unchanged.
