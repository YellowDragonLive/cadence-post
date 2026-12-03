@echo off
setlocal EnableExtensions
set "REPO_ROOT=%~dp0.."
for %%I in ("%REPO_ROOT%") do set "REPO_ROOT=%%~fI"
set "SISTER_SRC=%REPO_ROOT%\..\cadence-cut\src"
for %%I in ("%SISTER_SRC%") do set "SISTER_SRC=%%~fI"
set "PYTHONPATH=%REPO_ROOT%\src;%SISTER_SRC%;%PYTHONPATH%"
set "PY_EXE=X:\ai_tool\vmd_studio_repo\backend\.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"
"%PY_EXE%" -m cadence_post %*
exit /b %ERRORLEVEL%
