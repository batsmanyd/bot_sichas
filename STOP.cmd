@echo off
cd /d "%~dp0"
docker compose -f compose.demo.yaml down
if errorlevel 1 pause
