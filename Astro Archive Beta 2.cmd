@echo off
setlocal
cd /d "%~dp0"
set "ASTRO_ARCHIVE_ROOT=%~dp0"
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; try { $root=$env:ASTRO_ARCHIVE_ROOT; $desktop=[Environment]::GetFolderPath('Desktop'); if (-not $desktop) { exit }; $path=Join-Path $desktop 'Astro Archive Beta 2.lnk'; $icon=Join-Path $root 'Interface\assets\logo.ico'; if ((Test-Path -LiteralPath $icon -PathType Leaf) -and -not (Test-Path -LiteralPath $path)) { $shell=New-Object -ComObject WScript.Shell; $link=$shell.CreateShortcut($path); $link.TargetPath=Join-Path $root 'Astro Archive Beta 2.cmd'; $link.WorkingDirectory=$root; $link.IconLocation=$icon + ',0'; $link.Save() } } catch { }"
start "" ".runtime\python\pythonw.exe" start.pyw
