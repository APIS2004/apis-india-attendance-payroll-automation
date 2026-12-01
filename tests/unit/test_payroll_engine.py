"""Module 4 salary engine: the HO salary sheet's formulas, Excel rounding, PF ceilings, ESIC, NPS, payslip words.
Synthetic figures only (shaped like the FY 2026-27 compensation structure)."""

from __future__ import annotations

from datetime import date

import pytest

from payroll.engine import Master, MonthInputs, calculate, fixed_structure, pf_wages, xround, xroundup
from payroll.payslip import render_payslip, rupees_in_words
from payroll.policy import PayrollPolicy

POLICY = PayrollPolicy()
OCT = (date(2026, 10, 1), date(2026, 10, 31))
SEP = (date(2026, 9, 1), date(2026, 9, 30))
REIMB = {"meal_voucher": 9600, "telephone": 5000, "health": 3000, "books": 5000, "uniform": 5000, "fuel": 5000,
         "driver": 3000}


def senior(**kw) -> Master:
    base = dict(code="T0001", category="HO", cadre="C", grade="C1", designation="General Manager", min_wages=24500,
                ctc=300000, employer_pf_ctc=1800, mediclaim=900, gift=1250, reimbursements=REIMB, pf_on_full_basic=True,
                vpf_percent=12, nps_percent=10)
    base.update(kw)
    return Master(**base)


def month(paid: float, period=OCT, **kw) -> MonthInputs:
    return MonthInputs(month_start=period[0], month_end=period[1], paid_days=paid, **kw)


def test_excel_rounding():
    assert [xround(v) for v in (0.5, 1.5, 2.5, -2.5, 2.4999)] == [1, 2, 3, -3, 2]     # Python's round(2.5) == 2
    assert [xroundup(v) for v in (0.01, 1.0, 140.0000000001, -0.2)] == [1, 1, 140, -1]


def test_fixed_structure_from_ctc():
    fx = fixed_structure(senior(), POLICY)
    assert fx["variable_holdback"] == 24000                 # C1 at Head Office: 8% of CTC
    assert fx["basic"] == 150000                            # 50% of CTC (above the minimum wage)
    assert fx["hra"] == 75000                               # 50% of Basic (the remainder is larger)
    assert fx["cea"] == 6000                                # cadre C
    assert fx["reimbursement_total"] == 35600
    assert fx["special"] == 5450                            # the balance
    assert fx["gross_earnings"] == 236450


def test_full_month_matches_the_payslip_layout():
    r = calculate(senior(), month(31, tds=35000), POLICY)
    assert r.gross_earned == 236450 and r.reimbursement_earned == 35600
    assert r.deductions == {"tds": 35000, "pf": 18000, "esic": 0, "loan": 0, "advance": 0, "other": 0, "nps": 15000}
    assert r.meal_voucher_deduction == 9600
    assert r.net_salary == 168450 and r.net_pay == 194450       # 272050 - (68000 + 9600)
    assert r.employer == {"pf": 3000, "esic": 0}               # employer PF is always capped
    assert r.ctc_earned == 236450 + 35600 + 3000


def test_loss_of_pay_prorates_every_component():
    r = calculate(senior(pf_on_full_basic=False), month(27), POLICY)
    earned = {e.key: e.earned for e in r.earnings}
    assert earned["basic"] == xround(150000 / 31 * 27) == 130645
    assert earned["hra"] == xround(75000 / 31 * 27)
    assert r.lop_days == 4
    assert r.deductions["pf"] == 3000                           # capped at 25,000 x 12%


def test_minimum_wage_floor_and_low_salary_esic():
    m = Master(code="T0002", category="HO", cadre="W", grade="W3", min_wages=18600, ctc=21000, employer_pf_ctc=1800)
    fx = fixed_structure(m, POLICY)
    assert fx["basic"] == 18600 and fx["cea"] == 0
    assert fx["gross_earnings"] < 21000
    r = calculate(m, month(31), POLICY)
    assert r.esic_applicable
    assert r.deductions["esic"] == xroundup(r.gross_earned * 0.75 / 100)
    assert r.employer["esic"] == xround(r.gross_earned * 3.25 / 100)
    assert r.deductions["pf"] == xround(18600 * 0.12)


def test_pf_ceiling_changes_inside_september():
    # 15,000 until 16-Sep, 25,000 from 17-Sep: the cap applies to each part (sheet: 960 + MIN(24500*12%*14/30, 1400))
    assert pf_wages(24500, POLICY, *SEP) == pytest.approx(15000 * 16 / 30 + 24500 * 14 / 30)
    m = Master(code="T0003", category="HO", cadre="O", grade="O5", min_wages=24500, ctc=40000, employer_pf_ctc=1800)
    r = calculate(m, month(30, SEP), POLICY)
    assert r.deductions["pf"] == 2332
    assert calculate(m, month(31, (date(2026, 8, 1), date(2026, 8, 31))), POLICY).deductions["pf"] == 1800


def test_overrides_fixed_basic_fixed_nps_and_no_pf():
    m = senior(basic=420000, ctc=700000, cadre="D", grade="D", nps_amount=10000, pf_applicable=False)
    r = calculate(m, month(31), POLICY)
    assert r.fixed["basic"] == 420000
    assert r.deductions["nps"] == 10000
    assert r.deductions["pf"] == 0 and r.employer["pf"] == 0


def test_variable_rules_by_category_and_grade():
    from payroll.engine import variable_percent

    assert variable_percent(senior(grade="M1"), POLICY) == 0
    assert variable_percent(senior(category="Sales", grade="M1"), POLICY) == 10
    assert variable_percent(senior(category="Sales", grade="C2"), POLICY) == 15
    assert variable_percent(senior(category="Sales", grade="M4", designation="Territory Sales Manager"), POLICY) == 0
    assert variable_percent(senior(variable_percent=5), POLICY) == 5


def test_month_inputs_arrear_and_deductions():
    r = calculate(senior(), month(31, arrear=1000, variable_pay=5000, loan=2000, advance=500, other_deductions=100), POLICY)
    keys = {e.key: e.earned for e in r.earnings}
    assert keys["arrear"] == 1000 and keys["variable"] == 5000
    assert r.total_deductions == 18000 + 15000 + 2000 + 500 + 100


@pytest.mark.parametrize("amount,words", [
    (194450, "Rupees One Lakh Ninety Four Thousand Four Hundred and Fifty Only"),
    (0, "Rupees Zero Only"),
    (105, "Rupees One Hundred and Five Only"),
    (12345678, "Rupees One Crore Twenty Three Lakh Forty Five Thousand Six Hundred and Seventy Eight Only"),
])
def test_rupees_in_words(amount, words):
    assert rupees_in_words(amount) == words


def test_payslip_pdf_and_password():
    from io import BytesIO

    from pypdf import PdfReader

    r = calculate(senior(), month(31, tds=35000), POLICY)
    line = {"code": "T0001", "name": "Test Person", "master": {"code": "T0001", "pan": "ABCDE1234F"}, "result": r.as_dict(),
            "total_days": 31, "paid_days": 31.0}
    pdf = render_payslip(line, "October 2026", POLICY, draft=False)
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    assert "Payslip for the Month of October 2026" in text and "NET PAY : 194450.00" in text
    assert "Car Lease" not in text                       # zero rows are left out
    locked = PdfReader(BytesIO(render_payslip(line, "October 2026", POLICY, draft=True, password="ABCDE1234F")))
    assert locked.is_encrypted and locked.decrypt("ABCDE1234F")
    assert "DRAFT" in locked.pages[0].extract_text()
