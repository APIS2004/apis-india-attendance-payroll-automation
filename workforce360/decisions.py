"""Business inputs Workforce360 still needs (docs/workforce360/BUSINESS_DECISION_REGISTER.md). Shown on the Overview so
HR sees what each missing input blocks. A calculation that depends on an OPEN item is never shown as approved."""

from __future__ import annotations

OPEN = "OPEN"

DECISIONS: tuple[dict, ...] = (
    {"id": "D01", "area": "Workforce", "need": "Contract worker register (worker ID, name, contractor, department, joining date)",
     "blocks": "Confirming employment type for people not in Pocket HRMS; contractor-wise views"},
    {"id": "D02", "area": "Workforce", "need": "Meaning of each employee number series (plain numbers, C, SM, NP, (N))",
     "blocks": "Contractor mapping of the numbers in the sheet"},
    {"id": "D03", "area": "Contractors", "need": "Contractor / agency list with agreement periods",
     "blocks": "Contractor master and contractor-wise strength"},
    {"id": "D04", "area": "Organisation", "need": "Approved plant, department, process and production-line lists",
     "blocks": "Confirming department labels in the sheet; process and line views"},
    {"id": "D05", "area": "Shifts", "need": "Shift master: start and end times, breaks, weekly off",
     "blocks": "Shift-wise reporting and checking shift text against hours"},
    {"id": "D06", "area": "Hours", "need": "How incentive / extra hours are calculated (beyond 8.5 hours for everyone?)",
     "blocks": "Validated incentive hours; the sheet's hours are shown as reported"},
    {"id": "D07", "area": "Overtime", "need": "OT policy for on-roll employees and for contract workers",
     "blocks": "Overtime register and OT exceptions"},
    {"id": "D08", "area": "Incentive", "need": "Incentive rate or scheme and its approver",
     "blocks": "Incentive amounts (no amount is calculated today)"},
    {"id": "D09", "area": "Budget", "need": "Manpower budget for the financial year (headcount and cost, by department)",
     "blocks": "Budget versus actual"},
    {"id": "D10", "area": "Cost", "need": "Source of actual manpower cost (payroll, contractor invoices) and cost centres",
     "blocks": "Labour cost and cost per hour"},
    {"id": "D11", "area": "Scope", "need": "Plants and departments in the first release",
     "blocks": "Plant dimension (today every row belongs to the one plant sheet)"},
    {"id": "D12", "area": "Governance", "need": "Approvers for attendance corrections, OT, incentive and the monthly report",
     "blocks": "Approval workflow"},
    {"id": "D13", "area": "Governance", "need": "Monthly closing date and MIS recipients",
     "blocks": "Month closing and scheduled MIS emails"},
    {"id": "D14", "area": "Governance", "need": "Owner of the contract worker data after go-live",
     "blocks": "Who keeps the register up to date"},
)


def decisions() -> list[dict]:
    return [{**d, "status": OPEN} for d in DECISIONS]
