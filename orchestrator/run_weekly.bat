@echo off
rem Weekly investment workflow (screen -> reports -> bundle -> summary -> analyst),
rem run by Windows Task Scheduler. It pauses at the human touchpoints; check
rem with `python -m app.main status` (see README).
cd /d "%~dp0"
if not exist output mkdir output
set "PY=..\..\.venv_invest\Scripts\python.exe"
if not exist "%PY%" set "PY=..\.venv_invest\Scripts\python.exe"
"%PY%" -m app.main weekly >> output\scheduled_runs.log 2>&1
