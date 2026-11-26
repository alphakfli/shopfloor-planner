@echo off
cd /d "%~dp0"
if not exist "pyproject.toml" (
  echo This file must be run from the project folder, not from inside a zip archive.
  echo Open D:\Project\ShopFloorPlanner in File Explorer and double-click it there.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\activate.bat" (
  echo Run install_windows.bat first.
  pause
  exit /b 1
)
call ".venv\Scripts\activate.bat"
echo Opening ShopFloor Planner in your browser. Close this window to stop it.
streamlit run app\streamlit_app.py
pause
