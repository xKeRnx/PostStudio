@echo off
setlocal
cd /d "%~dp0"
set "STUDIO_PYTHON=python"
if exist ".venv\Scripts\python.exe" set "STUDIO_PYTHON=.venv\Scripts\python.exe"
echo Generating the icon...
"%STUDIO_PYTHON%" make_icon.py
if errorlevel 1 exit /b 1
echo Building PostStudio...
"%STUDIO_PYTHON%" -m PyInstaller --noconfirm --onefile --windowed --name PostStudio ^
  --icon post_studio.ico ^
  --add-data "example_post.json:." ^
  --add-data "post_studio.ico:." ^
  --hidden-import browser_window ^
  --hidden-import cdp ^
  --hidden-import secretstore ^
  post_studio.py
if errorlevel 1 exit /b 1
echo Built dist\PostStudio.exe
