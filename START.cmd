@echo off
cd /d "%~dp0"
docker compose -f compose.demo.yaml up --build -d --wait
if errorlevel 1 (pause & exit /b 1)
start "" http://127.0.0.1:8091/demo
