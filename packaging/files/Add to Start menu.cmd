@echo off
rem Creates a Start menu entry for this copy, for the current user only.
set "APP=%~dp0LLMOptimiser.exe"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "$l=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Programs')+'\LLMOptimiser.lnk');$l.TargetPath=$env:APP;$l.WorkingDirectory=Split-Path $env:APP;$l.Save()"
if errorlevel 1 (echo The entry could not be created.) else (echo LLMOptimiser is now in the Start menu.)
pause
