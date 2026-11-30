"""Personal identifiers are masked before a question leaves APIS (ai/redact.py)."""

from __future__ import annotations

from ai.redact import mask


def test_identifiers_are_replaced_by_placeholders():
    text = ("Employee SL00157, PAN ABCDE1234F, Aadhaar 1234 5678 9012, mobile +91 98765 43210, "
            "mail ravi.kumar@apisindia.com, account 123456789012345, IFSC HDFC0001234.")
    out, found = mask(text)
    for secret in ("SL00157", "ABCDE1234F", "1234 5678 9012", "98765 43210", "ravi.kumar@apisindia.com",
                   "123456789012345", "HDFC0001234"):
        assert secret not in out, secret
    assert found == {"EMAIL": 1, "PAN": 1, "AADHAAR": 1, "IFSC": 1, "PHONE": 1, "ACCOUNT_NO": 1, "EMPLOYEE_CODE": 1}
    assert "[PAN]" in out and "[EMPLOYEE_CODE]" in out


def test_ordinary_hr_text_is_left_alone():
    text = "Draft a leave application for 3 days from 12-Dec-2026; casual leave is 12 days a year under policy HR-7."
    assert mask(text) == (text, {})
