@echo off
rem Kurulum gerektirmeden kaynak klasorden calistirir; gezgin bir ust klasorde acilir.
cd /d "%~dp0"
python -m elris2d_web --dir "%~dp0.."
pause
