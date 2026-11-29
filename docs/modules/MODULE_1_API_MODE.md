# Module 1 API mode and the payroll check (P13)

## API mode: the Head Office day from Pocket HRMS

**Screen:** Attendance Automation › API mode (Pocket HRMS). Changing it needs MANAGE_SETTINGS; building a day needs UPLOAD_AND_SEND.

**Code:** `daily/apimode.py` and `api/routers/apimode.py`.

### What replaces what

| Daily upload | In API mode |
|---|---|
| Attendance Summary | Built from Get Attendance (status, planned shift, punches) and the Pocket HRMS employee master |
| On Duty Report | Built from the approved application on the same Get Attendance record |
| Permission Report | **Still uploaded.** No permission data was found in the Pocket HRMS APIs |

### How a day is built (nothing guessed)

1. **HR maps every value.** Each Pocket HRMS day status and application type gets a Module 1 meaning:

   | Meaning | What it does |
   |---|---|
   | Decide from punches | The counting rules decide from the punches, as for an uploaded row |
   | Leave (full day) | Needs the leave code, e.g. `PL` |
   | Leave (half day) | Needs the leave code |
   | Week off | |
   | Holiday | |
   | On duty | Uses the first on-duty code of the counting rules |
   | Work from home | Uses the first work-from-home code of the counting rules |
   | Ignore | Applications only |

2. **Unmapped values block the day.** A day that holds a value HR has not mapped is not built, and the screen lists the values. API mode cannot be switched **on** while any value seen in the last 45 days is unmapped.
3. **Only approved applications apply.** For each person, an approved application wins over the day status. A pending one changes nothing and is listed.
4. **The rest of Module 1 is unchanged.** The day is built as the *same rows* the Attendance Summary parser produces. Counting rules, HOD routing, emails, history and the day check all work exactly as for an uploaded day.
5. **Emails wait for approval.** In API mode they always wait on "Approve emails", whatever the send-mode setting.

### Modes

| Mode | What happens |
|---|---|
| Off (default) | Today's behaviour: files only. |
| Parallel run | "Compare" builds the API day in memory and compares it, person by person, with the uploaded day. It shows the agreement %, each difference, and the Pocket HRMS value behind it. Nothing is stored. |
| On | "Build this day from Pocket HRMS" stores the day as a new version; the earlier version is kept. |

**What "On" also does:**
- **Daily job:** when no Attendance Summary is in the inbox, it builds yesterday from Pocket HRMS. It rebuilds the day to pick up late approvals, unless that day's emails were already sent.
- **Upload page:** it shows only the Permission Report box. A "use files for this day" switch brings the other boxes back as a fallback; an uploaded Summary replaces the API day as a new version.
- **Permission Report:** an upload for an API-built day rebuilds the day from Pocket HRMS with the permission applied.
- **Recalculate:** recalculating an API day rebuilds it from Pocket HRMS.

### Recommended switch-over

1. Sync Centre › Sync day status for 2–4 days you have already uploaded.
2. API mode › map every value.
3. Choose the categories to include. "Use the categories of the last uploaded day" fills them in.
4. Mode **Parallel run** › Compare each of those days. Read every difference.
5. When the days agree, or every difference is understood and accepted by HR, switch the mode **On**.
6. For the first 1–2 weeks, keep checking the day check and the Approve emails screen before approving.

## Payroll check (Module 4, VIEW_PAYROLL)

**Screen:** Payroll Management › Payroll check.

**Code:** `payroll/check.py`, endpoint `GET /api/v1/payroll/check`. Every view is audited.

It shows, for a month, each employee's attendance next to what Pocket HRMS paid:
- **Attendance** from Module 1 and Module 2.
- **Pay** from a salary snapshot fetched on the Latest salary page, compared with the previous snapshot.

These are facts and comparisons only: **no pay is calculated** and nothing is called an error.

| Check | Meaning |
|---|---|
| Absent; gross unchanged | Absent day(s) this month, and gross is the same as in the previous snapshot |
| Attendance, no processed payroll | Attendance recorded, but Pocket HRMS has no processed payroll |
| Paid, no attendance | Processed payroll, but no attendance recorded this month (while other people's days were recorded) |
| Paid after leaving | Processed payroll, and the last working date is before the month |
| Missing punches open | Missing punches this month, to regularise before payroll |

**Usual order:**
1. After Pocket HRMS processes the month's payroll, run `python main.py pocket-salary` on the server.
2. Open Payroll check for the month, choosing that snapshot.
3. Go through "Only to check" before salaries are released.
