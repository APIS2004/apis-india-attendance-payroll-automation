# Workforce360: business decision register

Inputs the business team still has to give. The same list is shown on the Workforce overview screen
(`workforce360/decisions.py`). Nothing that depends on an OPEN item is shown as an approved figure.

| ID | Decision / input needed | Owner | Status | Impact (what it unlocks) | Resolution |
|---|---|---|---|---|---|
| D01 | Contract worker register: worker ID, name, contractor, department, joining date | HR / Plant HR | OPEN | Confirmed employment type for people not in Pocket HRMS; contractor-wise views | |
| D02 | Meaning of each employee number series (plain numbers, C, SM, NP, (N)) | Plant HR | OPEN | Contractor mapping of the numbers in the sheet | |
| D03 | Contractor / agency list with agreement periods | HR / Finance | OPEN | Contractor master and contractor-wise strength | |
| D04 | Approved plant, department, process and production-line lists (including what "Wed" means) | Plant Operations | OPEN | Confirmed department names; process and line views | |
| D05 | Shift master: start and end times, breaks, weekly off | Plant Operations | OPEN | Shift-wise reporting; checking shift text against hours | |
| D06 | How incentive / extra hours are calculated (beyond 8.5 hours for everyone?) and what "Total Working Hours" means | HR | OPEN | Validated incentive hours | |
| D07 | OT policy for on-roll employees and for contract workers | HR / Finance | OPEN | Overtime register and OT exceptions | |
| D08 | Incentive rate or scheme and its approver | HR / Finance | OPEN | Incentive amounts | |
| D09 | Manpower budget for the financial year (headcount and cost, by department) | Finance | OPEN | Budget versus actual | |
| D10 | Source of actual manpower cost (payroll, contractor invoices) and cost centres | Finance | OPEN | Labour cost and cost per hour | |
| D11 | Plants and departments in the first release | HR leadership | OPEN | Plant dimension | |
| D12 | Approvers for attendance corrections, OT, incentive and the monthly report | HR leadership | OPEN | Approval workflow | |
| D13 | Monthly closing date and MIS recipients | HR leadership | OPEN | Month closing and scheduled MIS emails | |
| D14 | Owner of the contract worker data after go-live | HR leadership | OPEN | Who keeps the register up to date | |

Status values: OPEN, UNDER_REVIEW, APPROVED, REJECTED, DEFERRED.
