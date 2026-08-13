@echo off
setlocal
cd /d D:\Hermes\jaguar_mcp_bridge
if not exist logs mkdir logs
set PYTHONIOENCODING=utf-8
set PYTHONPATH=
python server.py >> logs\autostart.log 2>&1
