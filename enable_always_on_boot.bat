@echo off
rem Elevates via Windows UAC and registers APIS Attendance Automation as a boot-time SYSTEM service + firewall rule.
powershell -NoProfile -Command "Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-NoExit','-File','C:\APIS_Attendance_Automation\app\deploy\scripts\register_tasks.ps1','-System'"
