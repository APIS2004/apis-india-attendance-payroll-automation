"""Payslip PDF, laid out like APIS's current payslip ("Payslip for the Month of October 2026").

Built from a payroll line exactly as calculated (payroll_line.result / master), so a payslip can be re-issued identically.
Rows that are zero in both Fixed and Earned are left out, as on the current payslip. A payslip from a run that is not
LOCKED, or from a payroll policy APIS has not approved, carries a DRAFT mark.

Optional password (AES-256): the employee's PAN in capitals, or the employee code (payroll policy -> payslips).
"""

from __future__ import annotations

import io
import json
import secrets

from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from payroll.policy import PayrollPolicy

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n: int) -> str:
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def rupees_in_words(amount: float) -> str:
    """Indian numbering: 194450 -> 'Rupees One Lakh Ninety Four Thousand Four Hundred and Fifty Only'."""
    n = int(round(abs(amount)))
    paise = int(round((abs(amount) - int(abs(amount))) * 100)) if abs(amount) != n else 0
    if n == 0:
        words = "Zero"
    else:
        parts = []
        crore, n = divmod(n, 10_000_000)
        lakh, n = divmod(n, 100_000)
        thousand, n = divmod(n, 1000)
        hundred, rest = divmod(n, 100)
        if crore:
            parts.append(rupees_in_words(crore)[7:-5] + " Crore")
        if lakh:
            parts.append(_two(lakh) + " Lakh")
        if thousand:
            parts.append(_two(thousand) + " Thousand")
        if hundred:
            parts.append(_ONES[hundred] + " Hundred")
        if rest:
            parts.append(("and " if parts else "") + _two(rest))
        words = " ".join(parts)
    if amount < 0:
        words = "Minus " + words
    if paise:
        words += f" and {_two(paise)} Paise"
    return f"Rupees {words} Only"


def _money(v: float) -> str:
    return f"{v:,.2f}".replace(",", "")


def _date(iso: str | None) -> str:
    if not iso:
        return ""
    y, m, d = iso[:10].split("-")
    return f"{d}/{m}/{y}"


def payslip_password(master: dict, policy: PayrollPolicy) -> str | None:
    if not policy.payslips.password_protect:
        return None
    pan = (master.get("pan") or "").strip().upper()
    rule = policy.payslips.password_rule
    if rule == "PAN":
        return pan or None
    if rule == "CODE":
        return master["code"].upper()
    return pan or master["code"].upper()


def render_payslip(line: dict, month_title: str, policy: PayrollPolicy, draft: bool, password: str | None = None) -> bytes:
    """line: {"code", "name", "master": {...}, "result": {...}, "total_days", "paid_days"} (payroll line, unmasked)."""
    m, r = line["master"], line["result"]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=f"Payslip {line['code']} {month_title}",
                            author=policy.company.name, subject="Payslip")
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=8.5, leading=11)
    bold = ParagraphStyle("bb", parent=base, fontName="Helvetica-Bold")
    title = ParagraphStyle("t", parent=bold, fontSize=13, leading=16, alignment=1)
    centre = ParagraphStyle("c", parent=base, alignment=1)
    head = ParagraphStyle("h", parent=bold, fontSize=10, leading=13, alignment=1)

    story = [Paragraph(policy.company.name, title), Paragraph(policy.company.address, centre), Spacer(1, 3),
             Paragraph(f"Payslip for the Month of {month_title}", head), Spacer(1, 6)]

    def kv(label: str, value) -> list:
        return [Paragraph(label + " :", bold), Paragraph(str(value if value not in (None, "") else ""), base)]

    details = [
        kv("Employee Code", line["code"]) + kv("Name", line["name"]),
        kv("Department", m.get("department")) + kv("Designation", m.get("designation")),
        kv("Grade", m.get("grade")) + kv("Gender", m.get("gender")),
        kv("Date of Joining", _date(m.get("date_of_joining"))) + kv("HQ Location", (m.get("location") or "").upper()),
        kv("Bank Name", m.get("bank_name")) + kv("Bank Account Number", m.get("bank_account")),
        kv("IFSC", m.get("ifsc")) + kv("PAN No.", m.get("pan")),
        kv("EPF Account No", m.get("pf_number")) + kv("UAN No.", m.get("uan")),
        kv("ESI No.", m.get("esi_number")) + kv("Month Days", f"{line['total_days']:.2f}"),
        kv("LOP Days", f"{line['total_days'] - line['paid_days']:.2f}") + kv("Paid Days", f"{line['paid_days']:.2f}"),
    ]
    dt = Table(details, colWidths=[32 * mm, 56 * mm, 42 * mm, 52 * mm])
    dt.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.black), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
    story += [dt, Spacer(1, 6)]

    earn = [(e["label"], e["fixed"], e["earned"]) for e in r["earnings"] + r["reimbursements"] if e["fixed"] or e["earned"]]
    d = r["deductions"]
    ded_labels = (("tds", "Income Tax"), ("pf", "Employee PF"), ("esic", "Employee ESIC"), ("nps", "NPS"),
                  ("loan", "Loan"), ("advance", "Salary Advance"), ("other", "Other Deductions"))
    deds = [(label, d.get(k, 0)) for k, label in ded_labels if d.get(k)]
    if r.get("meal_voucher_deduction"):
        deds.append(("Meal Voucher", r["meal_voucher_deduction"]))
    rows = [[Paragraph("EARNINGS", bold), Paragraph("Fixed", bold), Paragraph("Earned", bold),
             Paragraph("DEDUCTIONS", bold), Paragraph("AMOUNT", bold)]]
    for i in range(max(len(earn), len(deds))):
        e = earn[i] if i < len(earn) else ("", None, None)
        dd = deds[i] if i < len(deds) else ("", None)
        rows.append([Paragraph(e[0], base), _money(e[1]) if e[1] is not None else "",
                     _money(e[2]) if e[2] is not None else "", Paragraph(dd[0], base),
                     _money(dd[1]) if dd[1] is not None else ""])
    fixed_total = sum(x[1] for x in earn)
    earned_total = r["gross_earned"] + r["reimbursement_earned"]
    ded_total = sum(x[1] for x in deds)
    rows.append([Paragraph("TOTAL GROSS PAY", bold), _money(fixed_total), _money(earned_total),
                 Paragraph("DEDUCTION TOTAL", bold), _money(ded_total)])
    t = Table(rows, colWidths=[66 * mm, 23 * mm, 23 * mm, 46 * mm, 24 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, colors.black), ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.black),
        ("LINEABOVE", (0, -1), (-1, -1), 0.6, colors.black), ("LINEAFTER", (2, 0), (2, -1), 0.6, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF2F7")), ("ALIGN", (1, 0), (2, -1), "RIGHT"),
        ("ALIGN", (4, 0), (4, -1), "RIGHT"), ("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
    story += [t, Spacer(1, 6)]
    net = earned_total - ded_total
    story += [Paragraph(f"NET PAY : {_money(net)}", ParagraphStyle("n", parent=bold, fontSize=10.5, leading=14)),
              Paragraph(f"({rupees_in_words(net)})", base), Spacer(1, 10),
              Paragraph("Note : This is a system-generated payslip and hence does not require a signature.", base)]

    def watermark(canvas, _doc):
        if draft:
            canvas.saveState()
            canvas.setFont("Helvetica-Bold", 50)
            canvas.setFillColor(colors.Color(0.85, 0.1, 0.1, alpha=0.18))
            canvas.translate(A4[0] / 2, A4[1] / 2)
            canvas.rotate(35)
            canvas.drawCentredString(0, 0, "DRAFT - NOT APPROVED")
            canvas.restoreState()

    doc.build(story, onFirstPage=watermark, onLaterPages=watermark)
    pdf = buf.getvalue()
    if password:
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf)))
        writer.encrypt(user_password=password, owner_password=secrets.token_urlsafe(24), algorithm="AES-256")
        out = io.BytesIO()
        writer.write(out)
        pdf = out.getvalue()
    return pdf


def line_for_payslip(ln) -> dict:
    """A PayrollLine row -> the dict render_payslip needs (unmasked master)."""
    return {"code": ln.employee_code, "name": ln.employee_name, "master": json.loads(ln.master),
            "result": json.loads(ln.result), "total_days": ln.total_days, "paid_days": float(ln.paid_days)}
