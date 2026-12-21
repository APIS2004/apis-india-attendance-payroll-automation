"""Local stand-in for reports.bizom.in, built from the live pages' structure (2026-12-21) for an end-to-end test.

20447 and 6472 download straight away as .csv; 4218 is prepared in the background (like Bizom's Recent Downloads) and
served as a .csv.zip. Login: username/password fields, hidden OTP box, input#login button. Credentials are fake test ones.
"""
import io, sys, threading, time, zipfile, http.cookies
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

USER, PASS = "TESTUSER", "test-only-pass"
IST = timezone(timedelta(hours=5, minutes=30))
STATE = {"downloads": []}     # (date, rid, name, token, bytes)
LOG = []


def ymd(d): return d.strftime("%Y-%m-%d")
def today(): return datetime.now(IST).date()


def csv_for(rid, day):
    d = ymd(day)
    if rid == "20447":
        return ("Date,Emp Id,Emp Name,Emp Designation,Zone,Reporting_Manager,Status,Attendance Time,First Transaction Time,"
                "Last Transaction Time,Time Spent In Market,KM_traveled\n"
                f'"{d}","SL00157","Test Person One","SO","North","Mgr A","Present","09:10:00","09:30:00","18:10:00","420","35"\n'
                f'"{d}","SL00158","Test Person Two","SO","North","Mgr A","Present","10:05:00","10:20:00","17:40:00","380","22"\n')
    if rid == "6472":
        return ("User_Name,Employee_Id,For_Date,Status,Attendance_Time,EOD_Time\n"
                f'"Test Person One","SL00157","{d}","Marked","09:10:00","18:15:00"\n'
                f'"Test Person Two","SL00158","{d}","Marked","10:05:00","17:45:00"\n')
    return ("Call_Start_Date,EMP_Id,User_Name,Call_ID,Call_Start_Time,Call_End_Time,Total_Time_Spent,Call_Status,Order_Value,"
            "Distance_Variance(Mtrs),Outlet_Id,Outlet_Name\n"
            f'"{d}","SL00157","Test Person One","1","10:00:00","10:12:00","0:12:0","PC","1500","20","O1","Shop 1"\n'
            f'"{d}","SL00158","Test Person Two","2","11:00:00","11:05:00","0:5:0","UPC","0","40","O2","Shop 2"\n')


LOGIN = """<html><body><form action="/users/login" method="get">
<input type="hidden" name="_method" value="POST">
<input class="username-input form-control" id="username" name="username" type="text">
<input class="password-input form-control" id="password" name="password" type="password">
<input class="otp-input form-control" id="otp" name="otp" type="hidden">
<button class="btn-link" id="otpresendbtn" type="submit" style="display:none"></button>
<input class="form-control btn btn-login" id="login" type="button" value="Login">
</form><div id="err"></div><script>
document.getElementById('login').onclick=async()=>{
 const r=await fetch('/users/dologin',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
   body:'u='+encodeURIComponent(username.value)+'&p='+encodeURIComponent(password.value)});
 if(r.ok){location.href='/reports/index'}else{document.getElementById('err').innerText='Invalid username or password'}};
</script></body></html>"""

VIEW = """<html><body><h3>%(title)s</h3>
<form><select multiple style="display:none"><option>2026-01-01 to 2026-01-02</option></select></form>
<div id="reportrange" style="cursor:pointer;display:inline-block;border:1px solid #ccc;padding:5px">
 <i class="fa fa-calendar"></i>&nbsp;<span>%(t)s to %(t)s</span> <b class="caret"></b></div>
<div class="btn-group"><button type="button" class="btn btn-primary" title="Click update to view report">Update</button>
 <button type="button" class="btn btn-primary dropdown-toggle" data-toggle="dropdown"><span class="caret"></span></button>
 <ul class="dropdown-menu" style="display:none"><li><a href="javascript:void(0)" id="dl"><i class="fa fa-download"></i> Download</a></li>
 <li><a href="javascript:void(0)">Clear Cache</a></li><li><a href="/reportdownloads/reportDownloadList">Recent Downloads</a></li></ul></div>
<div class="daterangepicker dropdown-menu" style="display:none;position:absolute;top:40px"><div class="ranges"><ul>
 <li data-range-key="Today">Today</li><li data-range-key="Yesterday">Yesterday</li><li data-range-key="Last 7 Days">Last 7 Days</li>
 <li data-range-key="Custom Range">Custom Range</li></ul></div></div>
<script>
const span=document.querySelector('#reportrange span'), drp=document.querySelector('.daterangepicker'), menu=document.querySelector('.btn-group .dropdown-menu');
document.getElementById('reportrange').onclick=()=>drp.style.display='block';
drp.querySelectorAll('li').forEach(li=>li.onclick=()=>{const k=li.dataset.rangeKey;
  if(k==='Yesterday')span.innerText='%(y)s to %(y)s'; else if(k==='Today')span.innerText='%(t)s to %(t)s';
  else if(k==='Last 7 Days')span.innerText='%(w)s to %(t)s'; drp.style.display='none';});
document.querySelector('.dropdown-toggle').onclick=()=>menu.style.display='block';
document.getElementById('dl').onclick=()=>{menu.style.display='none';
  const m=span.innerText.match(/(\\d{4}-\\d{2}-\\d{2}) to (\\d{4}-\\d{2}-\\d{2})/);
  if('%(rid)s'==='4218'){fetch('/reports/queue/%(rid)s?from='+m[1]+'&to='+m[2]);alert('Report is being prepared. Check Recent Downloads.');}
  else{location.href='/reports/download/%(rid)s?from='+m[1]+'&to='+m[2];}};
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _auth(self):
        c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c.get("sess") and c["sess"].value == "ok"

    def _send(self, code, body, ctype="text/html", extra=()):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        for k, v in extra: self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def do_POST(self):
        if self.path == "/users/dologin":
            q = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            ok = q.get("u", [""])[0] == USER and q.get("p", [""])[0] == PASS
            LOG.append(("login", ok))
            return self._send(200 if ok else 401, "ok" if ok else "no", extra=[("Set-Cookie", "sess=ok; Path=/")] if ok else [])
        self._send(404, "")

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query); p = u.path
        if p == "/users/login": return self._send(200, LOGIN)
        if not self._auth(): return self._send(302, "", extra=[("Location", "/users/login")])
        t = today(); y = t - timedelta(days=1)
        if p == "/reports/index": return self._send(200, "<html><body>Reports</body></html>")
        if p.startswith("/reports/view/"):
            rid = p.rsplit("/", 1)[1]
            return self._send(200, VIEW % {"title": rid, "t": ymd(t), "y": ymd(y), "w": ymd(t - timedelta(days=6)), "rid": rid})
        if p.startswith("/reports/download/"):
            rid = p.rsplit("/", 1)[1]; d = datetime.strptime(q["from"][0], "%Y-%m-%d").date()
            LOG.append(("download", rid, q["from"][0], q["to"][0]))
            name = {"20447": "Attendancereport", "6472": "AttendanceAndEODReport"}[rid] + f"-{int(time.time())}-ab12cd.csv"
            return self._send(200, csv_for(rid, d), "text/csv", [("Content-Disposition", f'attachment; filename="{name}"')])
        if p.startswith("/reports/queue/"):
            rid = p.rsplit("/", 1)[1]; d = datetime.strptime(q["from"][0], "%Y-%m-%d").date()
            LOG.append(("queued", rid, q["from"][0], q["to"][0]))
            def later():
                time.sleep(8)
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr(f"CallVarianceReport-{int(time.time())}-9c3cd2e.csv", csv_for(rid, d))
                STATE["downloads"].insert(0, (ymd(t), rid, f"CallVarianceReport-{int(time.time())}-9c3cd2e.csv.zip",
                                              f"tok{int(time.time()*1000)}", buf.getvalue()))
            threading.Thread(target=later, daemon=True).start()
            return self._send(200, "queued")
        if p == "/reportdownloads/reportDownloadList":
            rows = "".join(f"<tr><td>{a}</td><td>{r}</td><td>{n}</td><td>Click here</td><td>1 KB</td>"
                           f"<td><a href='/reportdownloads/index/{tok}'>Download</a></td></tr>" for a, r, n, tok, _ in STATE["downloads"])
            rows += "<tr><td>2026-12-19</td><td>4218</td><td>Old.csv.zip</td><td></td><td></td><td><a href='/reportdownloads/index/old'>Download</a></td></tr>"
            return self._send(200, f"<html><body><table><tr><th>Date</th><th>Report Id</th><th>Report Name</th><th>Comment</th>"
                                   f"<th>Size</th><th>Link</th></tr>{rows}</table></body></html>")
        if p.startswith("/reportdownloads/index/"):
            tok = p.rsplit("/", 1)[1]
            for a, r, n, tk, data in STATE["downloads"]:
                if tk == tok:
                    LOG.append(("fetched", r, n))
                    return self._send(200, data, "application/zip", [("Content-Disposition", f'attachment; filename="{n}"')])
            return self._send(404, "gone")
        self._send(404, "")


def serve(port):
    s = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s
