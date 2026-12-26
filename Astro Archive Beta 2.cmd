@echo off
setlocal
cd /d "%~dp0"
start "" ".runtime\python\pythonw.exe" start.pyw
rem Shortcuts with the logo and the taskbar id (next to this file, on the desktop, in the Start menu).
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0Core\desktop\shortcuts.ps1" -Root "%~dp0." >nul 2>&1
