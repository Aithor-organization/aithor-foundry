@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" -m platform_candidate_v014.desktop --workspace "%~dp0platform_candidate_v014\user-workspace"
) else if exist ".planning-venv\Scripts\pythonw.exe" (
  start "" ".planning-venv\Scripts\pythonw.exe" -m platform_candidate_v014.desktop --workspace "%~dp0platform_candidate_v014\user-workspace"
) else (
  echo Create a Python 3.12+ venv first: py -3.12 -m venv .venv - see docs\LOCAL_SETUP.md.
  pause
)
