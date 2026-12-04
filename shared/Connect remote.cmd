@echo off
setlocal
set "TS=%ProgramFiles%\Tailscale\tailscale.exe"
if not exist "%TS%" (
  echo Install Tailscale on this laptop first.
  pause
  exit /b 1
)
echo Connect Sara's laptop to the team's Tailscale account. Complete any sign-in shown.
"%TS%" up
if errorlevel 1 goto failed
"%TS%" serve --bg --https=8443 http://127.0.0.1:3102
if errorlevel 1 goto failed
"%TS%" serve --bg --https=443 http://127.0.0.1:3101
if errorlevel 1 goto failed
echo Use the HTTPS address on port 443 to open the dashboard from the approved laptop.
"%TS%" serve status
pause
exit /b 0
:failed
echo Remote setup is incomplete. Check the Tailscale message above.
pause
exit /b 1
