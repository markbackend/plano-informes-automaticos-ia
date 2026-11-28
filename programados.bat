@echo off
rem Lo llama el Programador de tareas de Windows cada hora. Se para en la carpeta del proyecto (lee el .env y
rem las rutas relativas de ahí) y anota la salida en logs\programados.log.
cd /d "%~dp0"
if not exist logs mkdir logs
".venv\Scripts\python.exe" -m informes programados --carpeta definiciones >> logs\programados.log 2>&1
