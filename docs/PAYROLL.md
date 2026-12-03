# Module 4: Payroll

Monthly Head Office payroll from the salary master and the attendance the portal already holds, with an approval trail,
exports for the bank and the statutory returns, and payslips emailed to each employee.

## Screens (Payroll Management)

| Screen | Who | What it does |
|---|---|---|
| Payroll dashboard | View payroll | Policy status, readiness (salary master, emails, bank / PAN), runs by month, prepare a month |
| Payroll run | View; prepare = Payroll Officer; approve / lock = Administrator | Progress (Prepare, Submitted, Approved, Locked), totals, checks, employees, month inputs per employee, import inputs from Excel, approve / send back / lock, Excel export, trail |
| Salary master | View; edit = Payroll Officer | Import the HO salary sheet (password protected is fine), employee details workbook (email, bank, PAN, UAN, ESI), edit one employee with change history |
| Payslip sharing | View; send = Administrator | Per employee: email, status (sent, test, no email, failed), send waiting payslips, send again to chosen people, view the PDF |
| Payroll policy | View; edit / approve = Administrator | Cut-off, LOP rules, approvers, payslip sharing, PF / ESIC, salary structure; records APIS's approval |

Roles: `PAYROLL` (Payroll Officer: `VIEW_PAYROLL`, `RUN_PAYROLL`) and `ADMIN` (adds `APPROVE_PAYROLL`). HR Operators and
viewers do not see salary figures. The Command Centre shows only the payroll *state* (no amounts).

## How pay is calculated (from the HO salary sheet, FY 2026-27)

Checked against APIS's October 2026 sheet: all 84 employees match on every column (fixed and earned components, gross,
reimbursements, PF, ESIC, NPS, deductions, net, CTC).

| Item | Rule |
|---|---|
| Variable held back | % of CTC by category and grade (HO / Roorkee M3-M6, C1-C4: 8%; Sales M1-M2 10%, M3-M6 12%, C1-C2 15%; Territory Sales Manager none) |
| Basic | MAX(CTC x 50%, minimum wage), or a fixed Basic for the employee (e.g. D grade) |
| HRA | MIN(CTC - held-back amounts - Basic, Basic x 50%) |
| CEA | cadre D / C / M 6,000; O / W 0 |
| Special Allowance | the balance after held-back amounts, Basic, HRA, CEA, LTA and reimbursements |
| Earned | each component ROUND(fixed / days in month x paid days) |
| PF | 12% of earned Basic up to the wage ceiling (15,000 until 16-Sep-2026, 25,000 from 17-Sep-2026; a change inside a month is applied to each part); "VPF" employees pay 12% of the full Basic; employer PF always capped; PF can be off per employee |
| ESIC | when fixed gross < 21,000: employee ROUNDUP(earned gross x 0.75%), employer ROUND(x 3.25%) |
| NPS | % of earned Basic, or a fixed amount |
| TDS | entered per month (default from the salary master, or imported with the sheet); automatic TDS projection awaits APIS finance |
| Meal vouchers | shown as an earning and deducted again (issued as vouchers) |
| Net pay (bank) | gross earned + reimbursements - deductions - meal vouchers |

Rounding is Excel's (half away from zero), not Python's.

## Paid days and LOP

Paid days = days in month - LOP from attendance - days before joining / after leaving - LOP adjustment, unless a paid-days
figure is entered (or taken from the salary sheet). LOP per day: Absent 1, Half day 0.5, Missing punch 0 (flagged), leave
types LWP / LOP / UL 1, Field Sales absent 1, all set in the policy. With a cut-off day, attendance after it is paid and
can be adjusted next month. Days with no processed attendance are paid and flagged, never guessed as absent.

## A month, step by step

1. Salary master: import the month's HO salary sheet (choose the month to also take its paid days, TDS, variable and recoveries).
2. Payroll dashboard: Prepare payroll for the month. Fix the checks marked as errors; review warnings.
3. Payroll Officer: Submit for approval. Administrator (someone else: maker-checker): Approve, or Send back with a reason.
4. Administrator: Lock. The run is final; download the Excel (salary register, bank advice, PF, ESIC, TDS, summary).
5. Payslip sharing: Send. Each employee gets one email with their own payslip PDF, password protected (PAN in capitals by
   default; the email says what the password is made of, never the password). Never sent twice unless chosen.
   Scheduled alternative: `python main.py payslips [--month YYYY-MM]`.

Payslips go to employees only from a LOCKED run calculated under a payroll policy APIS has approved. Until then they are
marked DRAFT. Any change to the policy makes it a new draft version that needs approval again.

## Awaiting APIS

The cut-off date, LOP rules, approvers and payslip password rule are set to sensible defaults and stay **draft** until an
Administrator records APIS's approval (Payroll policy > Record APIS approval, with the approval reference). Also open:
automatic TDS projection, professional tax for locations other than Delhi, and the gratuity / bonus provisions.

## Data and security

Bank account and PAN are masked in lists and in the change history; "Show full bank account and PAN" is audited. Workbook
passwords are used once in memory and never stored or logged. Exports write any text that starts with "=" as text.
Tables (migration 0028): `payroll_employee`, `payroll_employee_change`, `payroll_run`, `payroll_line`, `payroll_event`,
`payslip_dispatch`. Emails follow Settings > Email (test mode saves .eml files to `storage/outbox/payslips-YYYY-MM/`).
