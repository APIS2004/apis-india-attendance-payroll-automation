"""Salary calculation for one employee and one month - pure functions, no database.

Reproduces the formulas of APIS's Head Office salary sheet (see payroll/policy.py for the rules in words). Rounding is
Excel's: ROUND = half away from zero, ROUNDUP = away from zero, computed on the same double values Excel uses.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from payroll.policy import REIMBURSEMENTS, PayrollPolicy


def xround(value: float) -> int:
    """Excel ROUND(value, 0): half away from zero (Python's round() is half-to-even)."""
    d = Decimal(repr(round(value, 9)))
    return int(d.copy_abs().quantize(Decimal(1), rounding=ROUND_HALF_UP)) * (1 if d >= 0 else -1)


def xroundup(value: float) -> int:
    """Excel ROUNDUP(value, 0): away from zero."""
    v = round(value, 9)
    return int(math.ceil(v)) if v >= 0 else -int(math.ceil(-v))


@dataclass
class Master:
    """The fixed salary of one employee (salary master, from the HO salary sheet)."""

    code: str
    name: str = ""
    category: str = "HO"
    cadre: str = ""
    grade: str = ""
    designation: str = ""
    min_wages: float = 0
    ctc: float = 0                               # monthly CTC
    employer_nps: float = 0                      # held in CTC
    employer_pf_ctc: float = 0                   # employer PF provision held in CTC
    employer_esic_ctc: float = 0
    mediclaim: float = 0
    gift: float = 0
    lta: float = 0
    basic: float | None = None                   # fixed monthly Basic; None = % of CTC (policy), floored at minimum wage
    cea: float | None = None                     # None = by cadre (policy)
    variable_percent: float | None = None        # None = by category / grade (policy)
    reimbursements: dict[str, float] = field(default_factory=dict)
    pf_applicable: bool = True                   # False = not a PF member (no employee or employer PF)
    pf_on_full_basic: bool = False               # "VPF = Yes" in the sheet: PF on the whole earned Basic
    vpf_percent: float = 12
    nps_percent: float = 0
    nps_amount: float | None = None              # fixed monthly NPS instead of a % of Basic


@dataclass
class MonthInputs:
    month_start: date
    month_end: date
    paid_days: float
    variable_pay: float = 0          # variable paid out this month (not the monthly hold-back)
    arrear: float = 0
    tds: float = 0
    loan: float = 0
    advance: float = 0
    other_deductions: float = 0

    @property
    def total_days(self) -> int:
        return (self.month_end - self.month_start).days + 1


@dataclass
class Line:
    key: str
    label: str
    fixed: float
    earned: float


@dataclass
class Result:
    total_days: int
    paid_days: float
    lop_days: float
    fixed: dict[str, float]
    earnings: list[Line]
    reimbursements: list[Line]
    deductions: dict[str, float]           # tds, pf, esic, loan, advance, other, nps (the sheet's "Total Deductions")
    employer: dict[str, float]             # pf, esic
    gross_fixed: float                     # monthly fixed gross earnings (sheet AC)
    gross_earned: float                    # sheet AW
    reimbursement_earned: float            # sheet BF
    total_deductions: float                # sheet BN
    net_salary: float                      # sheet BO = AW - BN
    meal_voucher_deduction: float          # meal vouchers issued as vouchers
    net_pay: float                         # paid to the bank: BO + BF - meal vouchers
    ctc_earned: float                      # sheet BT = AW + BF + employer PF + employer ESIC
    pf_wage_ceiling: float
    esic_applicable: bool
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "total_days": self.total_days, "paid_days": self.paid_days, "lop_days": self.lop_days, "fixed": self.fixed,
            "earnings": [vars(e) for e in self.earnings], "reimbursements": [vars(e) for e in self.reimbursements],
            "deductions": self.deductions, "employer": self.employer, "gross_fixed": self.gross_fixed,
            "gross_earned": self.gross_earned, "reimbursement_earned": self.reimbursement_earned,
            "total_deductions": self.total_deductions, "net_salary": self.net_salary,
            "meal_voucher_deduction": self.meal_voucher_deduction, "net_pay": self.net_pay, "ctc_earned": self.ctc_earned,
            "pf_wage_ceiling": self.pf_wage_ceiling, "esic_applicable": self.esic_applicable, "notes": self.notes,
        }


def variable_percent(m: Master, policy: PayrollPolicy) -> float:
    if m.variable_percent is not None:
        return m.variable_percent
    s = policy.structure
    if (m.designation or "").strip().upper() in {d.upper() for d in s.no_variable_designations}:
        return 0
    for rule in s.variable_rules:
        if (m.category or "") in rule.categories and (m.grade or "") in rule.grades:
            return rule.percent
    return 0


def cea_amount(m: Master, policy: PayrollPolicy) -> float:
    if m.cea is not None:
        return m.cea
    return policy.structure.cea_by_cadre.get((m.cadre or "").strip().upper(), 0)


def fixed_structure(m: Master, policy: PayrollPolicy) -> dict[str, float]:
    """The monthly fixed salary from CTC (sheet columns Q..AL)."""
    s = policy.structure
    reimb = {k: float(m.reimbursements.get(k) or 0) for k, _ in REIMBURSEMENTS}
    variable = xround(m.ctc * variable_percent(m, policy) / 100)
    held = variable + m.employer_nps + m.employer_pf_ctc + m.employer_esic_ctc + m.mediclaim + m.gift
    gross_salary = m.ctc - held
    basic = xround(m.basic) if m.basic is not None else xround(max(m.ctc * s.basic_percent_of_ctc / 100, m.min_wages))
    hra = xround(max(0.0, min(gross_salary - basic, basic * s.hra_percent_of_basic / 100)))
    cea = cea_amount(m, policy)
    lta = m.lta
    reimb_total = sum(reimb.values())
    special = max(0.0, m.ctc - held - (basic + hra + cea + lta) - reimb_total)
    return {"variable_holdback": variable, "gross_salary": gross_salary, "basic": basic, "hra": hra, "cea": cea, "lta": lta,
            "special": special, "gross_earnings": basic + hra + cea + lta + special, "reimbursement_total": reimb_total,
            **{f"r_{k}": v for k, v in reimb.items()}}


EARNING_LABELS = (("basic", "Basic Salary"), ("hra", "House Rent Allowance"), ("cea", "Child Education Allowance"),
                  ("lta", "Leave Travel Allowance"), ("special", "Special Allowance"))


def pf_segments(policy: PayrollPolicy, start: date, end: date) -> list[tuple[float, int]]:
    """(wage ceiling, days) for each part of the month; more than one part when the ceiling changes inside the month."""
    segs: list[tuple[float, int]] = []
    d = start
    while d <= end:
        c = policy.statutory.ceiling_on(d)
        if segs and segs[-1][0] == c:
            segs[-1] = (c, segs[-1][1] + 1)
        else:
            segs.append((c, 1))
        d += timedelta(days=1)
    return segs


def pf_wages(earned_basic: float, policy: PayrollPolicy, start: date, end: date) -> float:
    """PF wages: earned Basic up to the ceiling, the cap applied to each part of the month separately (as the September
    2026 sheet does: MIN(Basic x 16/30, 15,000 x 16/30) + MIN(Basic x 14/30, 25,000 x 14/30))."""
    segs = pf_segments(policy, start, end)
    days = sum(n for _, n in segs)
    return sum(min(earned_basic * n / days, ceiling * n / days) for ceiling, n in segs)


def calculate(m: Master, inputs: MonthInputs, policy: PayrollPolicy) -> Result:
    st, pol = policy.statutory, policy.policy
    fx = fixed_structure(m, policy)
    total_days = inputs.total_days
    paid = max(0.0, min(float(inputs.paid_days), float(total_days)))
    notes: list[str] = []
    if paid != inputs.paid_days:
        notes.append(f"Paid days limited to 0..{total_days}")

    def earn(v: float) -> int:
        return xround(v / total_days * paid) if total_days else 0

    earnings = [Line(k, label, fx[k], earn(fx[k])) for k, label in EARNING_LABELS]
    if inputs.variable_pay:
        earnings.append(Line("variable", "Variable Pay", 0, xround(inputs.variable_pay)))
    if inputs.arrear:
        earnings.append(Line("arrear", "Arrear / Extra", 0, xround(inputs.arrear)))
    reimb = [Line(k, label, fx[f"r_{k}"], earn(fx[f"r_{k}"])) for k, label in REIMBURSEMENTS]
    gross_earned = sum(e.earned for e in earnings)
    reimb_earned = sum(r.earned for r in reimb)
    earned_basic = earnings[0].earned

    rate = st.pf_rate_percent / 100
    segs = pf_segments(policy, inputs.month_start, inputs.month_end)
    cap = segs[-1][0]
    if m.pf_applicable:
        pf_employer = xround(pf_wages(earned_basic, policy, inputs.month_start, inputs.month_end) * rate)
        pf_employee = xround(earned_basic * m.vpf_percent / 100) if m.pf_on_full_basic else pf_employer
    else:
        pf_employer = pf_employee = 0
    esic_applicable = fx["gross_earnings"] < st.esic_gross_limit
    esic_employee = xroundup(gross_earned * st.esic_employee_percent / 100) if esic_applicable else 0
    esic_employer = xround(gross_earned * st.esic_employer_percent / 100) if esic_applicable else 0
    if m.nps_amount is not None:
        nps = xround(m.nps_amount)
    else:
        nps = xround(earned_basic * m.nps_percent / 100) if m.nps_percent else 0

    deductions = {"tds": xround(inputs.tds), "pf": pf_employee, "esic": esic_employee, "loan": xround(inputs.loan),
                  "advance": xround(inputs.advance), "other": xround(inputs.other_deductions), "nps": nps}
    total_deductions = sum(deductions.values())
    net_salary = gross_earned - total_deductions
    meal = next(r.earned for r in reimb if r.key == "meal_voucher") if pol.meal_voucher_deducted else 0
    net_pay = net_salary + reimb_earned - meal
    if net_pay < 0:
        notes.append("Net pay is negative")
    return Result(
        total_days=total_days, paid_days=paid, lop_days=round(total_days - paid, 2), fixed=fx, earnings=earnings,
        reimbursements=reimb, deductions=deductions, employer={"pf": pf_employer, "esic": esic_employer},
        gross_fixed=fx["gross_earnings"], gross_earned=gross_earned, reimbursement_earned=reimb_earned,
        total_deductions=total_deductions, net_salary=net_salary, meal_voucher_deduction=meal, net_pay=net_pay,
        ctc_earned=gross_earned + reimb_earned + pf_employer + esic_employer, pf_wage_ceiling=cap,
        esic_applicable=esic_applicable, notes=notes)
