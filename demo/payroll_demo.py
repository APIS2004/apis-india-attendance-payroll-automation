"""SYNTHETIC payroll for the demo database: a salary master for the demo employees, an approved (demo) payroll policy,
a LOCKED October run with payslips saved to the outbox, and a DRAFT November run with LOP from the demo attendance.

Every figure, bank account and PAN here is made up (example.com addresses, "DEMO BANK"); nothing is ever delivered.
"""

from __future__ import annotations

import random

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import Settings
from database.models.daily import Employee
from payroll import dispatch, runs
from payroll.master import apply_changes
from payroll.policy import approve_policy

GRADES = [("O", "O4", 26000), ("O", "O5", 38000), ("M", "M1", 62000), ("M", "M2", 85000), ("M", "M4", 150000),
          ("C", "C1", 280000), ("W", "W3", 20500)]
REIMB = {"O": {}, "W": {}, "M": {"meal_voucher": 5200, "telephone": 2500, "health": 1500, "fuel": 5000},
         "C": {"meal_voucher": 9600, "telephone": 5000, "health": 3000, "books": 5000, "uniform": 5000, "fuel": 5000,
               "driver": 3000}}


def seed(session: Session, settings: Settings, log=print) -> None:
    rng = random.Random(20261130)
    people = list(session.scalars(select(Employee).order_by(Employee.code)))
    for i, e in enumerate(people):
        cadre, grade, base = GRADES[rng.randrange(len(GRADES))]
        ctc = round(base * rng.uniform(0.9, 1.15) / 10) * 10
        letters = "".join(rng.choice("ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(3))
        apply_changes(session, e.code, {
            "name": e.name, "department": e.department, "designation": "Executive (demo)",
            "category": "HO", "cadre": cadre, "grade": grade, "gender": rng.choice(["Male", "Female"]), "location": "Delhi",
            "date_of_joining": e.date_of_joining, "min_wages": 24500 if cadre != "W" else 18600, "ctc": ctc,
            "employer_pf_ctc": 1800, "mediclaim": 0 if cadre in ("O", "W") else 700,
            "reimbursements": REIMB[cadre], "pf_on_full_basic": cadre == "C", "nps_percent": 10 if cadre == "C" else 0,
            "email": None if i % 13 == 5 else f"{e.code.lower()}@example.com",
            "bank_name": "DEMO BANK", "bank_account": f"9{rng.randrange(10**11, 10**12)}", "ifsc": "DEMO0000123",
            "pan": None if i % 17 == 3 else f"DM{letters}{rng.randrange(1000, 9999)}{rng.choice('ABCDEFGHJK')}",
            "uan": f"10{rng.randrange(10**9, 10**10)}", "monthly_tds": 0 if ctc < 60000 else round(ctc * 0.06 / 100) * 100,
        }, "demo", "DEMO")
    log(f"  payroll: salary master for {len(people)} synthetic employees")

    approve_policy(session, "demo.approver", "DEMO - synthetic approval, not APIS's")
    october = runs.create_run(session, "2026-10", "demo.payroll")
    runs.submit(session, october, "demo.payroll", "Demo run")
    runs.approve(session, october, "demo.approver", "Demo approval", maker_checker_applies=True)
    runs.lock(session, october, "demo.approver")
    sent = dispatch.send_payslips(session, settings, october, "demo.approver")
    log(f"  payroll: October 2026 locked, payslips {sent['status']} (test mode: saved to the outbox)")
    november = runs.create_run(session, "2026-11", "demo.payroll")
    totals = runs.run_dict(november)["totals"]
    log(f"  payroll: November 2026 draft, {totals['employees']} employees, {totals['amounts'].get('lop_days', 0):g} LOP days")
