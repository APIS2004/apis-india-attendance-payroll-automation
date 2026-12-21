"""Download yesterday's (T-1) three Bizom reports into the Field Sales inbox with Selenium, so nobody has to download and
upload them by hand. The daily job (sales.jobs.run_daily) then picks them up from the inbox as before.

Reports (Bizom report IDs): 20447 Attendance, 4218 Call Variance, 6472 Attendance & EOD. For each one:
  sign in at reports.bizom.in -> /reports/view/<id> -> date picker "Yesterday" (checked: the range must read
  "<T-1> to <T-1>") -> Update menu -> Download -> wait for the file (straight to the browser's download folder, or else
  from Bizom's "Recent Downloads" list) -> unzip when Bizom sends a .csv.zip -> check it is that report, for T-1 ->
  save to the inbox as bizom_<id>_<YYYY-MM-DD>.csv.

Credentials only from env BIZOM_USERNAME / BIZOM_PASSWORD (the server's .env); never in Git, logs or errors.
Bizom's "Yesterday" is the only date the picker step supports, so this fetches T-1 only.
Downloads go to a temporary folder that is deleted afterwards (the raw files hold phone numbers, photos and GPS); the
inbox copies are deleted by the daily job once the day is complete.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Mapping

from sales import bizom

log = logging.getLogger(__name__)

BASE_URL = "https://reports.bizom.in"
ENV_USER, ENV_PASS, ENV_HEADLESS = "BIZOM_USERNAME", "BIZOM_PASSWORD", "BIZOM_HEADLESS"
ENV_DRIVER, ENV_ARGS = "BIZOM_CHROMEDRIVER", "BIZOM_CHROME_ARGS"     # optional: driver path / extra Chrome switches
# Bizom's own names for the report IDs (as listed on reports.bizom.in, checked 2026-12-21)
REPORTS = {"20447": "Attendance report", "4218": "Call Variance Report", "6472": "Attendance And EOD Report"}
EXPECTED_KIND = {"20447": bizom.ATTENDANCE, "4218": bizom.CALLS, "6472": bizom.EOD}
RANGE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+to\s+(\d{4}-\d{2}-\d{2})")
WAIT_PAGE = 60              # seconds for a page / control to appear
WAIT_FILE = 600             # seconds for Bizom to produce one report (Call Variance is the slow one)


class FetchError(RuntimeError):
    """Shown to the user / HR as-is. Never contains the password."""


@dataclass
class FetchResult:
    day: date
    saved: dict[str, str] = field(default_factory=dict)      # report id -> inbox file name
    failed: dict[str, str] = field(default_factory=dict)     # report id -> reason

    @property
    def ok(self) -> bool:
        return not self.failed and len(self.saved) == len(REPORTS)

    def as_dict(self) -> dict:
        return {"date": self.day.isoformat(), "saved": self.saved, "failed": self.failed, "ok": self.ok}


def credentials(env: Mapping[str, str] | None = None) -> tuple[str, str] | None:
    """(username, password) from the environment / .env, or None when not configured."""
    if env is None:
        from core.config import load_dotenv_if_present
        load_dotenv_if_present()
        env = os.environ
    user, pw = (env.get(ENV_USER) or "").strip(), env.get(ENV_PASS) or ""
    return (user, pw) if user and pw else None


def headless_default(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENV_HEADLESS) or "true").strip().lower() not in {"0", "no", "false"}


def inbox_name(report_id: str, day: date) -> str:
    return f"bizom_{report_id}_{day.isoformat()}.csv"


def range_text_matches(text: str, day: date) -> bool:
    """The date picker shows '2026-12-20 to 2026-12-20'; both ends must be the T-1 date."""
    m = RANGE_RE.search(text or "")
    return bool(m) and m.group(1) == m.group(2) == day.isoformat()


def unpack(name: str, data: bytes) -> tuple[str, bytes]:
    """Bizom sends big reports as '<name>.csv.zip': return the single CSV inside (read in memory, nothing extracted to
    disk, so no path in the archive is ever used). Other files are returned unchanged."""
    if not name.lower().endswith(".zip"):
        return name, data
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            members = [i for i in zf.infolist() if not i.is_dir() and i.filename.lower().endswith(".csv")]
            if len(members) != 1:
                raise FetchError(f"{name}: expected one CSV inside the zip, found {len(members)}.")
            if members[0].file_size > 200 * 1024 * 1024:
                raise FetchError(f"{name}: the CSV inside is larger than 200 MB.")
            return Path(members[0].filename).name, zf.read(members[0])
    except zipfile.BadZipFile as exc:
        raise FetchError(f"{name}: not a valid zip file.") from exc


def check_file(report_id: str, name: str, data: bytes, day: date) -> None:
    """The file must be the expected report and cover exactly T-1 (else Bizom ignored the date picker)."""
    try:
        rows = bizom.read_rows(data, name)
        kind = bizom.kind_of(rows)
        if kind != EXPECTED_KIND[report_id]:
            raise FetchError(f"report {report_id}: the downloaded file is not the {REPORTS[report_id]} "
                             f"(read as {bizom.LABEL.get(kind, 'an unknown file')}).")
        got = bizom.parse(rows).report_date
    except bizom.BizomError as exc:
        raise FetchError(f"report {report_id}: {exc}") from exc
    if got != day:
        raise FetchError(f"report {report_id}: the file is for {got:%d-%b-%Y}, not {day:%d-%b-%Y}.")


# ---------------------------------------------------------------- browser steps (need Chrome + selenium)

def _driver(download_dir: Path, headless: bool):
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    opts = webdriver.ChromeOptions()
    if headless:
        opts.add_argument("--headless=new")
    for arg in (os.environ.get(ENV_ARGS) or "").split():
        opts.add_argument(arg)
    opts.add_argument("--window-size=1400,1000")
    opts.add_argument("--disable-gpu")
    opts.add_experimental_option("prefs", {
        "download.default_directory": str(download_dir),
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
    })
    path = (os.environ.get(ENV_DRIVER) or "").strip()
    drv = webdriver.Chrome(options=opts, service=Service(path) if path else None)  # else Selenium Manager finds the driver
    try:                                           # headless Chrome needs downloads allowed explicitly
        drv.execute_cdp_cmd("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(download_dir)})
    except Exception:                              # pragma: no cover - older drivers
        pass
    return drv


def _wait(drv, timeout: int = WAIT_PAGE):
    from selenium.common.exceptions import NoSuchElementException, StaleElementReferenceException
    from selenium.webdriver.support.ui import WebDriverWait
    return WebDriverWait(drv, timeout, ignored_exceptions=(NoSuchElementException, StaleElementReferenceException))


def login(drv, user: str, password: str) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC

    drv.get(f"{BASE_URL}/users/login")
    box = _wait(drv).until(EC.visibility_of_element_located((By.ID, "username")))
    box.clear()
    box.send_keys(user)
    pw = drv.find_element(By.ID, "password")
    pw.clear()
    pw.send_keys(password)
    drv.find_element(By.ID, "login").click()
    deadline = time.time() + WAIT_PAGE
    while time.time() < deadline:
        try:
            if "/users/login" not in drv.current_url:
                return
            otp = drv.find_elements(By.ID, "otp")
            otp_shown = bool(otp) and otp[0].is_displayed()
        except Exception:                          # the page is changing under us (sign-in in progress): look again
            time.sleep(1)
            continue
        if otp_shown:
            raise FetchError("Bizom asked for a one-time password (OTP) at sign-in; the automatic download cannot answer it. "
                             "Ask Bizom to turn OTP off for this user, or download the reports by hand today.")
        time.sleep(1)
    raise FetchError("Bizom sign-in failed (still on the login page). Check BIZOM_USERNAME / BIZOM_PASSWORD in the server's .env.")


def _click(drv, el) -> None:
    drv.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
    try:
        el.click()
    except Exception:
        drv.execute_script("arguments[0].click();", el)


def _range_toggle(drv):
    """The date-range button: the visible element whose own text is '<date> to <date>'."""
    from selenium.webdriver.common.by import By
    for el in drv.find_elements(By.XPATH, "//*[contains(normalize-space(.), ' to ') and not(self::script)]"
                                          "[not(.//*[contains(normalize-space(.), ' to ')])]"):
        if el.is_displayed() and RANGE_RE.search(el.text or ""):
            return el
    return None


def pick_yesterday(drv, day: date) -> None:
    from selenium.webdriver.common.by import By

    toggle = _wait(drv).until(lambda d: _range_toggle(d))
    _click(drv, toggle)
    item = _wait(drv, 15).until(lambda d: next(
        (e for e in d.find_elements(By.CSS_SELECTOR, ".daterangepicker .ranges li[data-range-key='Yesterday'], "
                                                    ".daterangepicker .ranges li")
         if e.is_displayed() and e.text.strip().lower() == "yesterday"), None))
    _click(drv, item)
    _wait(drv, 15).until(lambda d: (t := _range_toggle(d)) is not None and range_text_matches(t.text, day))


def click_download(drv) -> None:
    """Open the caret menu under 'Update' and choose 'Download'."""
    from selenium.webdriver.common.by import By

    def _menu_item(d):
        for xp in ("//a[normalize-space(.)='Download']", "//button[normalize-space(.)='Download']",
                   "//li[normalize-space(.)='Download']"):           # the link itself first, its list row last
            for e in d.find_elements(By.XPATH, xp):
                if e.is_displayed():
                    return e
        return None

    if _menu_item(drv) is None:
        caret = _wait(drv).until(lambda d: next(
            (b for b in d.find_elements(By.CSS_SELECTOR, "button.dropdown-toggle, .btn-group button[data-toggle='dropdown'], "
                                                         "button[data-bs-toggle='dropdown']")
             if b.is_displayed()), None))
        _click(drv, caret)
    _click(drv, _wait(drv, 15).until(_menu_item))


def accept_alerts(drv) -> list[str]:
    """Accept any pop-up Bizom shows (e.g. 'report is being prepared'); returns their texts."""
    seen = []
    for _ in range(5):
        try:
            a = drv.switch_to.alert
        except Exception:
            break
        try:
            seen.append(a.text or "")
            a.accept()
        except Exception:
            break
    return seen


def recent_downloads(drv) -> list[dict]:
    """Rows of Bizom's 'Recent Downloads' page: date, report id, file name, link (newest first)."""
    from selenium.webdriver.common.by import By

    accept_alerts(drv)
    drv.get(f"{BASE_URL}/reportdownloads/reportDownloadList")
    _wait(drv).until(lambda d: d.find_elements(By.CSS_SELECTOR, "table tr"))
    out = []
    for tr in drv.find_elements(By.CSS_SELECTOR, "table tr"):
        cells = tr.find_elements(By.TAG_NAME, "td")
        links = tr.find_elements(By.XPATH, ".//a[contains(@href, '/reportdownloads/index/')]")
        if len(cells) >= 3 and links:
            out.append({"date": cells[0].text.strip(), "report_id": cells[1].text.strip(), "name": cells[2].text.strip(),
                        "href": links[0].get_attribute("href")})
    return out


def _finished_files(folder: Path) -> dict[str, float]:
    return {p.name: p.stat().st_mtime for p in folder.iterdir()
            if p.is_file() and not p.name.endswith((".crdownload", ".tmp", ".part"))}


def _wait_new_file(folder: Path, before: set[str], timeout: int) -> Path | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        new = [n for n in _finished_files(folder) if n not in before]
        if new and not any(p.name.endswith(".crdownload") for p in folder.iterdir()):
            return folder / sorted(new)[-1]
        time.sleep(2)
    return None


def fetch_report(drv, report_id: str, day: date, download_dir: Path, timeout: int = WAIT_FILE) -> tuple[str, bytes]:
    """One report for T-1: returns (file name, CSV bytes), already unzipped and checked."""
    try:
        known = {r["href"] for r in recent_downloads(drv) if r["report_id"] == report_id}
    except Exception:
        known = set()
    before = set(_finished_files(download_dir))
    drv.get(f"{BASE_URL}/reports/view/{report_id}")
    pick_yesterday(drv, day)
    click_download(drv)
    time.sleep(1)
    for msg in accept_alerts(drv):
        log.info("bizom report %s: pop-up after Download: %s", report_id, msg[:200])
    path = _wait_new_file(download_dir, before, min(timeout, 90))
    if path is None:
        # Bizom may prepare the file in the background: it then appears under 'Recent Downloads'
        deadline = time.time() + timeout
        while path is None and time.time() < deadline:
            fresh = [r for r in recent_downloads(drv) if r["report_id"] == report_id and r["href"] not in known]
            if fresh:
                before = set(_finished_files(download_dir))
                drv.get(fresh[0]["href"])
                path = _wait_new_file(download_dir, before, 180)
                break
            time.sleep(15)
    if path is None:
        raise FetchError(f"report {report_id}: Bizom did not produce the file within {timeout // 60} minutes.")
    name, data = unpack(path.name, path.read_bytes())
    path.unlink(missing_ok=True)
    check_file(report_id, name, data, day)
    return name, data


def fetch_yesterday(inbox: Path, day: date | None = None, headless: bool | None = None,
                    env: Mapping[str, str] | None = None, reports: tuple[str, ...] = tuple(REPORTS)) -> FetchResult:
    """Download T-1's Bizom reports into `inbox`. Each report is tried on its own: one failing does not stop the others."""
    from daily.jobs import yesterday_ist

    t1 = yesterday_ist()
    day = day or t1
    if day != t1:
        raise FetchError(f"Only yesterday ({t1:%d-%b-%Y}) can be downloaded automatically (Bizom's 'Yesterday' range); "
                         f"download {day:%d-%b-%Y} by hand.")
    creds = credentials(env)
    if creds is None:
        raise FetchError(f"Bizom credentials are not set: add {ENV_USER} and {ENV_PASS} to the server's .env.")
    result = FetchResult(day)
    inbox.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="bizom_"))
    drv = None
    try:
        drv = _driver(work, headless_default(env) if headless is None else headless)
        login(drv, *creds)
        for rid in reports:
            try:
                _, data = fetch_report(drv, rid, day, work)
                target = inbox / inbox_name(rid, day)
                tmp = target.with_suffix(".part")
                tmp.write_bytes(data)
                tmp.replace(target)                         # whole file appears at once for the daily job
                result.saved[rid] = target.name
                log.info("bizom report %s for %s saved to the inbox (%d bytes)", rid, day, len(data))
            except Exception as exc:
                msg = str(exc) if isinstance(exc, FetchError) else f"{type(exc).__name__}: {exc}"
                result.failed[rid] = msg[:500]
                log.warning("bizom report %s for %s failed: %s", rid, day, msg[:500])
    finally:
        if drv is not None:
            try:
                drv.quit()
            except Exception:
                pass
        shutil.rmtree(work, ignore_errors=True)
    return result
