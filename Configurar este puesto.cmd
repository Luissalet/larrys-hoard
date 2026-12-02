@echo off
setlocal DisableDelayedExpansion
set "relevo_module=relevo.setup"
set "relevo_minimized="
"%~dp0relevo\arrancar.cmd" %*
