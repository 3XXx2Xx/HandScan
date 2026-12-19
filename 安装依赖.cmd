@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -c "import sys; assert sys.version_info >= (3,11), 'Please install Python 3.11+'" || goto failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --only-binary=:all: --no-binary=proxy-tools -r requirements.txt || goto failed
echo HandScan is ready. Run the launcher in this directory.
exit /b 0
:failed
echo Installation failed. Check Python and the network.
if not defined HANDSCAN_NONINTERACTIVE if not defined MOJIAN_NONINTERACTIVE pause
exit /b 1
