@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto fallback
for %%V in (3.12 3.11 3.13 3) do (
    py -%%V -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
    if not errorlevel 1 (
        py -%%V start.py
        goto done
    )
)
:fallback
python start.py
:done
if errorlevel 1 (
    echo Check that Python 3.11 or 3.12 is installed. See README.md for help.
    pause
)
