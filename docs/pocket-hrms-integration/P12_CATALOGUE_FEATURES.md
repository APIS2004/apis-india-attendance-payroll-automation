# P12: features from the Pocket HRMS API catalogue (v1.4)

Source: the vendor document "Pocket HRMS API — Complete reference" v1.4, generated from their OpenAPI specification.
Every call is a **GET**. The client refuses the blocked endpoints by name before any request is made (`BLOCKED_ENDPOINTS` in `integrations/pockethrms/client.py`):
- `GetESSPassword`
- `GetEmployeeLending`
- every create, update, upload, payroll-input and separation endpoint

## What the application uses

| Feature | Endpoint(s) | How | Who sees it |
|---|---|---|---|
| Staging switch | all | `POCKET_HRMS_ENVIRONMENT=staging` in the server `.env` sends every call to `https://essapistaging.pockethrms.com/` | — |
| Reporting manager from the employee master | `GetEmployeeMasterSP` with `EmployeeFields: CODE,POCKETREPORTINGMANAGER`, paged 500 at a time | Synced after every employee-master run (about hourly) into `pocket_reporting_line`. The field name can be changed with `POCKET_HRMS_REPORTING_MANAGER_FIELD`. If Pocket HRMS rejects the field, the run fails as a warning and nothing changes. | Staff directory and profile (VIEW_INSIGHTS) |
| Official lists | `GetCategories`, `GetComboValues` | Synced once a day into `pocket_lookup`; a value no longer returned keeps its row with `missing_since` | `GET /api/v1/staff/lookups`; Data sync & quality report (VIEW_INSIGHTS) |
| "Changed since" | `ModifiedDate: >=dd/MM/yyyy` header | `client.employees.fetch_all(modified_since=…)`. Not scheduled: the hourly full sync stays, because it is what detects employees no longer returned. | — |
| Latest salary | `GetLastMonthSalary?employeeCode=` (one call per employee) | Fetched on request: up to 200 employees from the page, or everyone with `python main.py pocket-salary` on the server once a month after payroll. Stored per employee and fetch month in `pocket_salary` (net pay, gross, total deductions only). The scheduled job never calls it. | Module 4 › Latest salary (**VIEW_PAYROLL**) |
| Timesheets, projects, clients | `GetManagerTimesheetReport` (at most 60 days, dates as dd/MM/yyyy), `GetProjectMasterDetails`, `GetClientDetails` | Live on request; not stored. Columns are Pocket HRMS's own. | Reports › Timesheets & projects (VIEW_INSIGHTS) |
| Expense claims | `ExpenseHRReports` (`tripReport=ExpenseAPI`) | Live on request; not stored. Accepts JSON rows or an Excel file, because the report "defaults to Excel". | Reports › Expense claims (**VIEW_PAYROLL**) |

A reporting manager is chosen in this order, and the source is shown on screen:
1. The Pocket HRMS employee master (P12).
2. Pocket HRMS day status (P11).
3. The Module 1 routing master.

Data-quality report, new area "Local values vs Pocket HRMS lists":
- Departments in the Module 1 routing master that are not on Pocket HRMS's DEPARTMENT list.
- Categories on employees that are not on its category list.

These are only reported; nothing is renamed.

## The new permission: VIEW_PAYROLL

`config/security.yaml` gives `VIEW_PAYROLL` to **ADMIN only**. Give it to another role only by HR's decision; `main.py init-db` applies the change.

- Every salary view, salary refresh and expense-report view is written to the audit log.
- Salary amounts never appear in logs: the CLI prints counts only.

## Not used

- **Salary statement (`GetEmployeeLending`):** bank account, PAN, address, mobile and payslips.
- **Self-service password (`GetESSPassword`).**
- **All write endpoints.** The application is read-only towards Pocket HRMS.
- **Get Leave Data:** probe only.

## Server check

Run these read-only commands on the server. The probe prints structure only: field names, types and counts, never names, amounts or the token.

```
python tools\pocket_hrms_probe.py --env-file <app>\.env employee-config --values
python tools\pocket_hrms_probe.py --env-file <app>\.env employee-sp --header EmployeeFields=CODE,POCKETREPORTINGMANAGER --header Take=5
python tools\pocket_hrms_probe.py --env-file <app>\.env categories
python tools\pocket_hrms_probe.py --env-file <app>\.env combo-values
python tools\pocket_hrms_probe.py --env-file <app>\.env salary --param employeeCode=<one code>
python tools\pocket_hrms_probe.py --env-file <app>\.env timesheets --param fromDate=01/11/2026 --param toDate=28/11/2026
python tools\pocket_hrms_probe.py --env-file <app>\.env expenses --param status=All --param fromDate=01/11/2026 --param toDate=28/11/2026 --param tripReport=ExpenseAPI
```

If `employee-config` lists the reporting-manager field under another name, set `POCKET_HRMS_REPORTING_MANAGER_FIELD` to it.
