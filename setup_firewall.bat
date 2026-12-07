@echo off
echo Adding Windows Firewall rule for TCP port 8000...
netsh advfirewall firewall delete rule name="M5GpsTracker Server 8000" >nul 2>&1
netsh advfirewall firewall add rule name="M5GpsTracker Server 8000" dir=in action=allow protocol=TCP localport=8000
if %errorlevel%==0 (
    echo [OK] Firewall rule added for TCP 8000.
) else (
    echo [ERROR] Right-click setup_firewall.bat and choose Run as administrator.
)
pause
