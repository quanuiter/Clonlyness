@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
if not exist .venv\Scripts\python.exe (
  echo Lan dau chay: dang tao moi truong Python...
  %PY% -c "import sys; sys.exit(sys.version_info < (3,10))" || (echo Can Python 3.10 tro len: https://www.python.org/downloads/ & pause & exit /b 1)
  %PY% -m venv .venv || (echo Khong tao duoc venv & pause & exit /b 1)
)
echo Dang kiem tra thu vien...
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt || (pause & exit /b 1)
set PYTHONUTF8=1
.venv\Scripts\python -m messclone
pause
