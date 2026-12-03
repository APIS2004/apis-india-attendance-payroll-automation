"""Module 4 payroll policy: salary structure rules, statutory rules (PF, ESIC, NPS, TDS) and the payroll policy
(cut-off, LOP, approvers, payslip sharing).

The defaults reproduce APIS's Head Office salary sheet (FY 2026-27, "V_1_2026.10 HO Employee's Salary Sheet"):
  Basic        = ROUND(MAX(CTC x 50%, minimum wage))
  HRA          = ROUND(MIN(CTC - deductions-from-CTC - Basic, Basic x 50%))
  CEA          = by cadre (D / C / M 6,000; O / W 0)
  Special      = MAX(0, CTC - deductions-from-CTC - Basic - HRA - CEA - LTA - reimbursements)
  Earned       = ROUND(fixed / days in month x paid days), each component
  PF employee  = ROUND(MIN(earned Basic, wage ceiling) x 12%)  (VPF: 12% of the full earned Basic)
  PF employer  = ROUND(MIN(earned Basic, wage ceiling) x 12%)
  ESIC         = when fixed gross < 21,000: employee ROUNDUP(earned gross x 0.75%), employer ROUND(earned gross x 3.25%)
  NPS          = ROUND(earned Basic x the employee's NPS %)
  TDS          = entered each month (finance); not calculated here

Everything in "policy" (cut-off, LOP, approvers, payslip password) is a DRAFT until an Administrator records APIS's
approval. Payroll can be prepared from a draft policy, but payslips are marked DRAFT and are never sent to employees.
"""

from __future__ import annotations

import json
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from core.timeutils import now_utc
from database.models.daily import AppSetting

SETTING_KEY = "payroll_policy"
REIMBURSEMENTS = (
    ("meal_voucher", "Meal Voucher Reimbursement"),
    ("telephone", "Tel Handset Accs and Int Reimbursement"),
    ("health", "Health and Wellness Reimbursement"),
    ("books", "Books Period and Prof Dev Reimbursement"),
    ("uniform", "Uniform and Attire Reimbursement"),
    ("fuel", "Fuel and Veh Maint Reimbursement"),
    ("driver", "Driver or Chauffer Salary"),
    ("car_lease", "Car Lease / Company Car Benefit"),
)
REIMBURSEMENT_KEYS = tuple(k for k, _ in REIMBURSEMENTS)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PfCeiling(_Strict):
    effective_from: date
    wage_ceiling: float = Field(gt=0)


class VariableRule(_Strict):
    """Variable pay held back from CTC each month, as a % of CTC, by category and grade (first match wins)."""

    categories: list[str]
    grades: list[str]
    percent: float = Field(ge=0, le=100)


class Structure(_Strict):
    basic_percent_of_ctc: float = Field(default=50, gt=0, le=100)
    hra_percent_of_basic: float = Field(default=50, ge=0, le=100)
    cea_by_cadre: dict[str, float] = Field(default_factory=lambda: {"D": 6000, "C": 6000, "M": 6000, "O": 0, "W": 0})
    variable_rules: list[VariableRule] = Field(default_factory=lambda: [
        VariableRule(categories=["HO", "Roorkee"], grades=["M3", "M4", "M5", "M6", "C1", "C2", "C3", "C4"], percent=8),
        VariableRule(categories=["Sales"], grades=["M1", "M2"], percent=10),
        VariableRule(categories=["Sales"], grades=["M3", "M4", "M5", "M6"], percent=12),
        VariableRule(categories=["Sales"], grades=["C1", "C2"], percent=15),
    ])
    no_variable_designations: list[str] = Field(default_factory=lambda: ["TERRITORY SALES MANAGER"])


class Statutory(_Strict):
    pf_rate_percent: float = Field(default=12, ge=0, le=100)
    # The EPF wage ceiling moved from 15,000 to 25,000 on 17-Sep-2026 (the September sheet splits the month 16 / 14 days).
    pf_ceilings: list[PfCeiling] = Field(default_factory=lambda: [
        PfCeiling(effective_from=date(2014, 9, 1), wage_ceiling=15000),
        PfCeiling(effective_from=date(2026, 9, 17), wage_ceiling=25000),
    ])
    esic_gross_limit: float = Field(default=21000, gt=0)       # fixed monthly gross BELOW this -> ESIC applies
    esic_employee_percent: float = Field(default=0.75, ge=0)
    esic_employer_percent: float = Field(default=3.25, ge=0)
    tds_mode: str = Field(default="MANUAL", pattern="^MANUAL$")  # entered per month by finance (calculation awaits APIS)
    professional_tax: dict[str, float] = Field(default_factory=dict)  # by work location; Delhi has none

    def ceiling_on(self, day: date) -> float:
        current = None
        for c in sorted(self.pf_ceilings, key=lambda c: c.effective_from):
            if c.effective_from <= day:
                current = c.wage_ceiling
        return current if current is not None else min(c.wage_ceiling for c in self.pf_ceilings)


class LopRules(_Strict):
    """Loss-of-pay days per attendance status (Module 1 / Field Sales). Days not recorded are paid and flagged."""

    absent: float = Field(default=1, ge=0, le=1)
    half_day: float = Field(default=0.5, ge=0, le=1)
    missing_punch: float = Field(default=0, ge=0, le=1)        # regularise before the cut-off; flagged, not deducted
    unpaid_leave_types: list[str] = Field(default_factory=lambda: ["LWP", "LOP", "UL"])
    field_sales_absent: float = Field(default=1, ge=0, le=1)


class Approver(_Strict):
    step: str                  # e.g. "HR review", "Finance approval"
    usernames: list[str] = Field(default_factory=list)


class PayslipSharing(_Strict):
    enabled: bool = True
    auto_send_on_approval: bool = False        # send to every employee as soon as the run is approved and locked
    password_protect: bool = True
    password_rule: str = Field(default="PAN", pattern="^(PAN|CODE|PAN_OR_CODE)$")
    subject: str = "Payslip for {month_name}"
    reply_to: str | None = None
    bcc: list[str] = Field(default_factory=list)


class Company(_Strict):
    name: str = "APIS INDIA LTD"
    address: str = "Head Office : 18/32, East Patel Nagar, New Delhi-110008"


class Policy(_Strict):
    """Cut-off, LOP and approvals: to be approved by APIS."""

    cutoff_day: int = Field(default=0, ge=0, le=31)   # 0 = whole month; else attendance up to this day, later days paid
    lop: LopRules = Field(default_factory=LopRules)
    approvers: list[Approver] = Field(default_factory=lambda: [Approver(step="Payroll approval")])
    maker_checker: bool = True                         # the approver must not be the person who submitted the run
    meal_voucher_deducted: bool = True                 # meal vouchers are issued as vouchers: shown as earning and deduction
    net_change_alert_percent: float = Field(default=20, ge=0)


class PayrollPolicy(_Strict):
    company: Company = Field(default_factory=Company)
    structure: Structure = Field(default_factory=Structure)
    statutory: Statutory = Field(default_factory=Statutory)
    policy: Policy = Field(default_factory=Policy)
    payslips: PayslipSharing = Field(default_factory=PayslipSharing)
    # approval of the whole policy by APIS (set only through approve_policy)
    approved: bool = False
    approved_by: str | None = None
    approved_at: str | None = None
    approval_reference: str | None = None
    version: int = 1

    @field_validator("version")
    @classmethod
    def _v(cls, v: int) -> int:
        return max(1, v)


def get_policy(session: Session) -> PayrollPolicy:
    row = session.get(AppSetting, SETTING_KEY)
    if not row:
        return PayrollPolicy()
    return PayrollPolicy.model_validate(json.loads(row.value))


def _put(session: Session, policy: PayrollPolicy, actor: str) -> PayrollPolicy:
    row = session.get(AppSetting, SETTING_KEY) or AppSetting(key=SETTING_KEY)
    row.value, row.updated_by = policy.model_dump_json(), actor
    session.add(row)
    session.flush()
    return policy


def save_policy(session: Session, body: dict, actor: str) -> PayrollPolicy:
    """Any change to the rules makes the policy a draft again (a new version that needs APIS approval)."""
    current = get_policy(session)
    rules = {k: v for k, v in body.items() if k in ("company", "structure", "statutory", "policy", "payslips")}
    new = PayrollPolicy.model_validate({**current.model_dump(mode="json"), **rules})
    if new.model_dump(include=set(rules)) != current.model_dump(include=set(rules)):
        new = new.model_copy(update={"approved": False, "approved_by": None, "approved_at": None,
                                     "approval_reference": None, "version": current.version + 1})
    return _put(session, new, actor)


def approve_policy(session: Session, actor: str, reference: str | None) -> PayrollPolicy:
    policy = get_policy(session).model_copy(update={"approved": True, "approved_by": actor,
                                                    "approved_at": now_utc().isoformat(), "approval_reference": reference})
    return _put(session, policy, actor)
