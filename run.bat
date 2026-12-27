@echo off
rem Запуск Reddit-бота через віртуальне оточення проєкту
cd /d "%~dp0"
".venv\Scripts\python.exe" bot.py
pause
