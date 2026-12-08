# DRAFT: email to Pocket HRMS (not sent)

> Status: **draft only. Do not send.** Email is in a testing phase. HR decides when and to whom this goes.
> Before sending, fill in the recipient, the sender and the tenant name. Never paste real employee codes or names;
> the examples below use placeholders.

---

**To:** [Pocket HRMS API support contact]
**Subject:** API requests for daily attendance: day status, applications, permissions and routing fields

Dear Pocket HRMS team,

We use the Pocket HRMS APIs to build our daily Head Office attendance. We now read your APIs instead of the Attendance Summary, On Duty Report and Permission Report Excel exports.

Testing showed six gaps. Could you tell us whether each item below exists already (under another name or token), can be enabled for our tenant, or is planned? An example request and the response shape we need is given for each one.

All calls use the same key in the `authorization` header (no `Bearer` prefix).

### 1. Day status and shift in GetAttendanceAPI

Your catalogue (v1.4) marks `GetAttendance` as legacy and recommends `GetAttendanceAPI`. Only `GetAttendance` returns the day status and the planned shift, and we depend on both.

Please confirm either:
- that `GetAttendance` will stay available, or
- that `GetAttendanceAPI` can return the fields below.

Please also send the full list of `Status` values, and the value used when no shift is assigned.

Request:
```
GET https://api.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI?FromDate=2026-11-26&ToDate=2026-11-26
authorization: <key>
```
Response we need (one row per employee and day; new fields marked):
```json
[
  {
    "EmployeeCode": "EMP001",
    "Date": "26/11/2026",
    "InTime": "09:10",
    "OutTime": "18:30",
    "Status": "Present",                 // new: day status
    "PlannedShift": "General Shift",     // new: shift name, or a fixed value such as "Shift Not Assigned"
    "PlannedShiftTime": "09:30 - 18:00"  // new
  }
]
```

### 2. Applications as structured fields, more than one per day

Today an application comes as one label in `ApplyType`, for example `"PL - FD"`. Please return:
- the leave or application code and the portion as separate fields;
- a list, so that two half-day applications on the same day (for example half-day leave plus half-day on duty) are both returned;
- the full list of application codes and portions for our tenant.

Response we need (inside each attendance row):
```json
"Applications": [
  {"Type": "PL", "Category": "Leave",   "Portion": "FirstHalf", "ApplyDate": "2026-11-20", "ApplyStatus": "Approved"},
  {"Type": "OD", "Category": "OnDuty",  "Portion": "SecondHalf", "ApplyDate": "2026-11-25", "ApplyStatus": "Pending"}
]
```
`Portion` would be one of `FullDay`, `FirstHalf`, `SecondHalf`.

### 3. Approval status as its own field

The approval state is currently in `Remarks`. When `Remarks` holds free text such as "Approved by HOD", we cannot tell whether the application was approved. Please add `ApplyStatus` (shown in item 2) with a fixed set of values: Approved, Pending, Rejected, Cancelled. Please also send the full list. Free-text remarks can stay in `Remarks`.

### 4. Permissions (short leave)

We found no endpoint that returns permissions. Today we upload the Permission Report Excel (EmployeeCode, PerDate, PerHour, PerToHour, Status). Is there an endpoint for this, or can one be added?

Request:
```
GET https://api.pockethrms.com/api/EmployeeMaster/GetPermissionData?FromDate=2026-11-26&ToDate=2026-11-26
authorization: <key>
```
(The endpoint name is only an example; please tell us the real one.)

Response we need:
```json
[
  {"EmployeeCode": "EMP001", "PermissionDate": "26/11/2026", "FromTime": "09:30", "ToTime": "11:30",
   "Status": "Approved", "ApprovedDate": "2026-11-26"}
]
```

### 5. HOD email and team-lead email in the employee master

`GetEmployeeMasterfiltered` returns the `HOD` name only. Asking for `HODEmail`, `TeamLead`, `ReportingManager`, `ManagerEmail` or `L1Manager` in `EmployeeFields` returned HTTP 400 ("none of the EmployeeFields tokens are configured for this company"). We need, per employee:
- the HOD's official email, or the HOD's employee code (we can then look up the email);
- the team lead's official email, if your system has a team lead.

Please tell us the token names, or enable them for our tenant.

Request:
```
GET https://api.pockethrms.com/api/EmployeeMaster/GetEmployeeMasterfiltered
authorization: <key>
EmployeeFields: Code,HOD,HODCode,HODEmail,TeamLeadEmail
```
Response we need:
```json
[
  {"Code": "EMP001", "HOD": "Hod Name", "HODCode": "EMP100", "HODEmail": "hod@company.example",
   "TeamLeadEmail": "lead@company.example"}
]
```

### 6. Data issues

- **Duplicate employee code.** One employee code appears twice in the employee master, differing only in letter case. Can codes be made unique regardless of case? We can send the code privately.
- **Empty values.** `InTime` and `OutTime` use `"-"` for no punch and `"Unswiped"` for a missing punch, and other fields use `"-"` for empty. Please confirm these are the only values used. A `null` for "no value" would be clearer.

If a staging tenant is the right place to test any of these, we can use `essapistaging.pockethrms.com`.

Thank you. We look forward to your reply.

Regards,
[Name]
[Designation], APIS India Ltd
