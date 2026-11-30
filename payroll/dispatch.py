"""Share payslips with employees: one email per employee with their payslip PDF (Gmail API, or the outbox in test mode).

Rules
  * Only a LOCKED run, calculated under a payroll policy APIS has approved, and only when payslip sharing is on.
  * Each employee gets their payslip once per run; a resend is an explicit action for chosen employees.
  * Employees with no email address are SKIPPED (and listed), never guessed.
  * Email settings are the application's (Settings -> Email): test mode saves .eml files to the outbox; a testing address
    receives every payslip instead of the employee, marked [TEST].
  * A send that may have reached Gmail (time-out) is never retried automatically.
  * The PDF is password protected per the policy; the email says what the password is made of, never the password.
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import Settings
from core.timeutils import now_utc
from daily.mailer import Attachment, MailError, build_message, send
from daily.settings_store import get_email_settings
from database.models.payroll import PayrollLine, PayrollRun, PayslipDispatch
from payroll.payslip import line_for_payslip, payslip_password, render_payslip
from payroll.policy import get_policy
from payroll.runs import RunError, _event, month_name, run_policy
from security.audit import record_activity

PENDING, SENT, SAVED, TEST, FAILED, SKIPPED = "PENDING", "SENT", "SAVED", "TEST", "FAILED", "SKIPPED"
DELIVERED = (SENT, SAVED, TEST)
SLEEP = time.sleep
PASSWORD_HINT = {"PAN": "your PAN in capital letters", "CODE": "your employee code in capital letters",
                 "PAN_OR_CODE": "your PAN in capital letters (or your employee code if PAN is not on record)"}


def blockers(session: Session, run: PayrollRun) -> list[str]:
    """Why payslips of this run cannot be shared yet (empty = they can)."""
    out = []
    policy = get_policy(session)
    if run.status != "LOCKED":
        out.append("The payroll run must be approved and locked first.")
    if not run.policy_approved:
        out.append("The run was calculated with a payroll policy APIS has not approved yet (payslips are drafts).")
    if not policy.payslips.enabled:
        out.append("Payslip sharing is switched off in the payroll policy.")
    return out


def prepare(session: Session, run: PayrollRun) -> dict:
    """One dispatch row per employee of the run (idempotent); returns counts by status."""
    existing = {d.employee_code: d for d in session.scalars(select(PayslipDispatch).where(PayslipDispatch.run_id == run.id))}
    for ln in session.scalars(select(PayrollLine).where(PayrollLine.run_id == run.id)):
        email = (line_for_payslip(ln)["master"].get("email") or "").strip() or None
        d = existing.get(ln.employee_code)
        if d is None:
            d = PayslipDispatch(run_id=run.id, employee_code=ln.employee_code, email=email,
                                status=PENDING if email else SKIPPED, last_error=None if email else "No email address")
            session.add(d)
        elif d.status in (PENDING, SKIPPED, FAILED):
            d.email = email
            if d.status == SKIPPED and email:
                d.status, d.last_error = PENDING, None
            elif not email:
                d.status, d.last_error = SKIPPED, "No email address"
    session.flush()
    return status_counts(session, run)


def status_counts(session: Session, run: PayrollRun) -> dict:
    return dict(Counter(s for (s,) in session.execute(select(PayslipDispatch.status).where(PayslipDispatch.run_id == run.id))))


def payslip_pdf(run: PayrollRun, line: PayrollLine, with_password: bool = True) -> tuple[bytes, str | None]:
    policy = run_policy(run)
    data = line_for_payslip(line)
    draft = run.status != "LOCKED" or not run.policy_approved
    password = payslip_password(data["master"], policy) if with_password else None
    return render_payslip(data, month_name(run.month), policy, draft=draft, password=password), password


def _bodies(name: str, month: str, policy, password: str | None) -> tuple[str, str]:
    hint = (f"The attachment is password protected: the password is {PASSWORD_HINT[policy.payslips.password_rule]}."
            if password else "")
    text = (f"Dear {name},\n\nPlease find attached your payslip for {month}.\n\n{hint}\n\n"
            f"This is a system-generated email from {policy.company.name} HR. For any question about your salary, "
            f"reply to this email or contact HR.\n")
    html = (f"<p>Dear {name},</p><p>Please find attached your payslip for <strong>{month}</strong>.</p>"
            + (f"<p>{hint}</p>" if hint else "")
            + f"<p style='color:#666;font-size:12px'>This is a system-generated email from {policy.company.name} HR. "
              f"For any question about your salary, reply to this email or contact HR.</p>")
    return html, text


def send_payslips(session: Session, settings: Settings, run: PayrollRun, actor: str, codes: list[str] | None = None,
                  resend: bool = False) -> dict:
    """Send PENDING / FAILED payslips (or, with resend, the chosen employees' again). Each outcome is committed before
    the next email so a stop half-way never sends anyone twice."""
    problems = blockers(session, run)
    if problems:
        raise RunError(" ".join(problems))
    prepare(session, run)
    cfg = get_email_settings(session, settings)
    policy = run_policy(run)
    live_policy = get_policy(session)
    month = month_name(run.month)
    outbox = settings.storage.area("outbox") / f"payslips-{run.month}"
    wanted = {c.upper() for c in codes} if codes else None
    rows = list(session.scalars(select(PayslipDispatch).where(PayslipDispatch.run_id == run.id)
                                .order_by(PayslipDispatch.employee_code)))
    lines = {ln.employee_code: ln for ln in session.scalars(select(PayrollLine).where(PayrollLine.run_id == run.id))}
    done = Counter()
    for d in rows:
        if wanted is not None and d.employee_code not in wanted:
            continue
        sendable = d.status in (PENDING, FAILED) or (resend and wanted is not None and d.status in DELIVERED)
        if not sendable:
            continue
        line = lines.get(d.employee_code)
        if line is None:
            continue
        testing = cfg.test_recipient
        if not d.email and not testing:
            d.status, d.last_error = SKIPPED, "No email address"
            done[SKIPPED] += 1
            continue
        pdf, password = payslip_pdf(run, line)
        html, text = _bodies(line.employee_name, month, policy, password)
        subject = live_policy.payslips.subject.replace("{month_name}", month)
        to = [d.email] if d.email else []
        if testing:
            would = d.email or "(no address on record)"
            html = f"<p style='background:#fff3cd;padding:6px'><strong>TEST</strong> - in live use this goes to {would}</p>" + html
            text = f"*** TEST EMAIL - in live use this goes to {would} ***\n\n" + text
            subject, to = "[TEST] " + subject, [testing]
        bcc = [] if testing else [a for a in live_policy.payslips.bcc if a.lower() not in {t.lower() for t in to}]
        message = build_message(cfg.sender or "payroll@localhost", to, subject, html, text,
                                [Attachment(f"Payslip_{d.employee_code}_{run.month}.pdf", pdf, "application/pdf")],
                                bcc=bcc, reply_to=live_policy.payslips.reply_to or cfg.reply_to)
        error = None
        for attempt in range(1, cfg.retry_attempts + 1):
            d.attempts += 1
            try:
                result = send(cfg, message, outbox)
                d.status = TEST if testing else result.status
                d.outbox_file, d.sent_at, d.sent_by = result.outbox_file, now_utc(), actor
                d.last_error = f"Test only: sent to {testing}; the employee has not received it." if testing else None
                error = None
                break
            except MailError as exc:
                error = str(exc)
                if exc.maybe_sent:
                    error += " - Gmail may have sent it: check the Sent folder before sending again."
                    break
                if attempt < cfg.retry_attempts:
                    SLEEP(2 ** attempt)
        if error:
            d.status, d.last_error = FAILED, error[:500]
        d.pdf_sha256 = hashlib.sha256(pdf).hexdigest()
        done[d.status] += 1
        session.commit()
    if done:
        _event(session, run, "PAYSLIPS_SENT", actor, detail={"mode": cfg.mode, "resend": resend, "status": dict(done)})
        record_activity(session, "PAYSLIP_SEND", "FAILED" if done[FAILED] else "SUCCESS", username=actor,
                        detail={"month": run.month, "mode": cfg.mode, "status": dict(done)})
    session.flush()
    return {"sent": dict(done), "status": status_counts(session, run), "mode": cfg.mode,
            "testing_address": bool(cfg.test_recipient)}


def dispatch_rows(session: Session, run: PayrollRun) -> list[dict]:
    lines = {ln.employee_code: ln for ln in session.scalars(select(PayrollLine).where(PayrollLine.run_id == run.id))}
    out = []
    for d in session.scalars(select(PayslipDispatch).where(PayslipDispatch.run_id == run.id)
                             .order_by(PayslipDispatch.employee_code)):
        ln = lines.get(d.employee_code)
        out.append({"code": d.employee_code, "name": ln.employee_name if ln else None,
                    "department": ln.department if ln else None, "net_pay": float(ln.net_pay) if ln else None,
                    "email": d.email, "status": d.status, "attempts": d.attempts, "note": d.last_error,
                    "sent_at": d.sent_at.isoformat() if d.sent_at else None, "sent_by": d.sent_by})
    return out
