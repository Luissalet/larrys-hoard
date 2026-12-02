@echo off
setlocal DisableDelayedExpansion
set "relevo_exe="
set "relevo_flags="
if defined RELEVO_PYTHON goto explicit
if exist "%~dp0..\python\python.exe" goto adjacent

for %%P in (py.exe) do set "relevo_exe=%%~$PATH:P"
if not defined relevo_exe goto system_python
set "relevo_flags=-3"
call :probe
if not errorlevel 1 goto launch

:system_python
set "relevo_exe="
for %%P in (python.exe) do set "relevo_exe=%%~$PATH:P"
if not defined relevo_exe goto missing
set "relevo_flags="
call :probe
if errorlevel 1 goto missing
goto launch

:explicit
for %%P in ("%RELEVO_PYTHON%") do set "relevo_exe=%%~fP"
if /i not "%relevo_exe%"=="%RELEVO_PYTHON%" goto invalid
goto portable
:adjacent
for %%P in ("%~dp0..\python\python.exe") do set "relevo_exe=%%~fP"
:portable
if not exist "%relevo_exe%" goto invalid
set "relevo_flags=-I"
call :probe
if errorlevel 1 goto invalid
goto launch

:probe
"%relevo_exe%" %relevo_flags% -B -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
exit /b %errorlevel%

:invalid
echo No se pudo utilizar el Python indicado.
echo Comprueba que es la ruta completa al python.exe autorizado, version 3.10 o posterior.
goto problem
:missing
echo Larry's Hoard necesita Python 3.10 o posterior habilitado en este equipo.
echo Usa la carpeta python junto a los lanzadores o indica su ruta en RELEVO_PYTHON.
:problem
pause
exit /b 1

:launch
pushd "%~dp0.." || exit /b 1
set "relevo_start="
if defined relevo_minimized set relevo_start=start "" /min
%relevo_start% "%relevo_exe%" %relevo_flags% -B -c "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module(sys.argv.pop(1),run_name='__main__',alter_sys=True)" "%~dp0.." "%relevo_module%" %*
set "relevo_result=%errorlevel%"
popd
if not "%relevo_result%"=="0" pause
exit /b %relevo_result%
