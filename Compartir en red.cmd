@echo off
setlocal DisableDelayedExpansion
set "relevo_module=relevo"
set "relevo_minimized=1"
"%~dp0relevo\arrancar.cmd" serve --share --open %*
