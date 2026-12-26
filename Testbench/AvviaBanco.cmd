@echo off
setlocal
cd /d "%~dp0.."
set "ROOT=%CD%\..\..\..\.."
set "K706_QF05_V02_DIR=%ROOT%\ROCO_K706_Backup_V3\Original_Firmware\MCU"
set "K706_QF05_V08=%ROOT%\CarOS\caros_QF05.V08.22.KMP00022.001121_TEST.bin"
set "PYTHONPATH=%ROOT%\ROCO_K706_Development\Local\py"
python -B Testbench\lab.py --port 8706 --profile caros
if errorlevel 1 pause
