@echo off
setlocal DisableDelayedExpansion
set "relevo_module=relevo"
set "relevo_minimized="
"%~dp0relevo\arrancar.cmd" demo --port 8922 --dir "%LOCALAPPDATA%\Relevo\piloto-equipo" --open %*
