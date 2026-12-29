@echo off
rem Run the SGX valuation screen. Used by Windows Task Scheduler (see README).
cd /d "%~dp0"
set "PY=..\..\.venv_invest\Scripts\python.exe"
if not exist "%PY%" set "PY=..\.venv_invest\Scripts\python.exe"
"%PY%" -m app.main >> output\scheduled_runs.log 2>&1
