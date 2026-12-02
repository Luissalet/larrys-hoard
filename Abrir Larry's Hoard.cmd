@echo off
setlocal DisableDelayedExpansion
set "relevo_module=relevo"
set "relevo_minimized=1"
if "%~1"=="" goto guided
"%~dp0relevo\arrancar.cmd" serve --open %*
:guided
set "relevo_module=relevo.setup"
set "relevo_minimized="
"%~dp0relevo\arrancar.cmd" --open-if-ready
