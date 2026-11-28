# Pocket HRMS Employee Master Field Mapping

Verified against `GET https://api.pockethrms.com/api/EmployeeMaster/GetEmployeeMasterfiltered` (`2,469` records returned, `2,468` unique `Code` values, `698` `EmpStatus = "Live"`).

## 1. Verified API Fields Returned

| API Field | Type | Non-Empty (of 2,469) | Sample / Format | Exposed in UI | Notes |
|---|---|---|---|---|---|
| `Code` | `str` | `2,469` | Uppercase/mixed code (e.g. `HO0034`, `SL00157`) | Yes (unique key) | **Primary identifier** (normalized `.strip().upper()`). Note: `SL00157` / `sl00157` appears twice (case duplicate). |
| `FName` | `str` | `2,469` | Full or first name | Yes (Name) | Populated for 100% of records (all 698 `Live` employees). |
| `MName` | `str \| None` | `48` | Middle name | Yes (Name) | Joined with `FName` / `LName`. |
| `LName` | `str \| None` | `131` | Last name | Yes (Name) | Joined with `FName` / `MName`. |
| `Name` | `str \| None` | `68` | Legacy/sparse name | Fallback only | Empty for 97% of employees; used only if `FName`+`MName`+`LName` is blank. |
| `Department` | `str \| None` | `2,368` | 52 unique departments | Yes | Used in KPIs, directory, filters, profile. |
| `Designation` | `str \| None` | `2,376` | 134 unique designations | Yes | Used in KPIs, directory, filters, profile. |
| `Grade` | `str \| None` | `808` | 22 unique grades (`M1`..`M6`, `O1`..`O5`, etc.) | Yes (Profile) | Shown in Employment/Organization info. |
| `Category` | `str` | `2,469` | `Head Office`, `Plant`, `Sales`, `AONE` | Yes (Profile/Filter) | Organizational category. |
| `Company` | `str` | `2,469` | `APIS INDIA LTD` | Yes (Profile) | Company name. |
| `Branch` | `str \| None` | `4` | e.g. `MUMBAI` | Yes (Profile) | Sparse branch field. |
| `Location` | `str \| None` | `1,694` | 388 unique locations | Yes | Used in KPIs, directory, filters, profile. |
| `City` | `str \| None` | `169` | 90 unique cities | Yes (Profile) | Organizational location detail. |
| `State` | `str \| None` | `665` | 26 unique states | Yes (Profile) | Organizational location detail. |
| `CostCentre` | `str \| None` | `1,207` | Cost centre string | Yes (Profile) | Organizational info. |
| `HOD` | `str \| None` | `729` | 24 distinct values (`NA`/`Na` = blank) | Yes | Normalized (`NA`/`Na` treated as blank; case-folded grouping for KPIs). |
| `EmpStatus` | `str` | `2,469` | `Live` (698), `Resignation` (1,601), `Separation` (123), `Suspension` (38), `Termination` (5), `Other` (2), `Abscond` (1), `Expired` (1) | Yes | `Live` maps to Active; all other statuses map to Inactive while preserving exact `EmpStatus` value. |
| `DateOfJoining` | `str` | `2,469` | `YYYY-MM-DDTHH:MM:SS` | Yes (Profile) | Normalized to `YYYY-MM-DD`. |
| `ConfirmationDate` | `str \| None` | `2,467` | `YYYY-MM-DDTHH:MM:SS` | Yes (Profile) | Normalized to `YYYY-MM-DD`. |
| `ResignationDate` | `str \| None` | `1,807` | `YYYY-MM-DDTHH:MM:SS` | Yes (Profile) | Normalized to `YYYY-MM-DD` (note: placeholder/historic dates exist for `Live` employees? No — shown as returned when valid/inactive). |
| `LastWorkingDate` | `str \| None` | `1,814` | `YYYY-MM-DDTHH:MM:SS` | Yes (Profile) | Normalized to `YYYY-MM-DD`. |
| `Email` | `str \| None` | `1,222` | Official email | Profile (optional) | Work email only; personal contact fields are excluded from directory/public views. |
| `PersonalEmail`, `PhoneNo`, `DateOfBirth`, `FatherName`, `Gender`, `MaritalStatus`, `TerminationDate`, `Remarks` | `str \| None` | Varies | Sensitive PII | **Excluded** | Not requested or not exposed in UI to protect employee privacy. |

## 2. Fields Verified Absent from Employee Master API

The following fields were probed and returned `400` ("none of the EmployeeFields tokens are configured for this company"):
- `ReportingManager`, `ReportingTo`, `Manager`, `ManagerName`, `ManagerCode`, `ManagerEmail`, `L1Manager`, `L2Manager`, `Supervisor`
- `HODEmail`, `SubSplitId`, `TeamLead`

**Handling:**
- `ReportingManager` is **not** invented from Pocket HRMS. If an employee code also exists in the local `daily.employee` routing master (imported from HR's routing Excel), the synced `StaffMember` record can display the local `reporting_manager` as an optional local enrichment; otherwise it displays `—` (`null`).
- `HOD` is populated directly from the Pocket HRMS `HOD` field (with `NA`/`Na` normalized to `null`).
