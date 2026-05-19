$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
& "C:\Users\Dell\OneDrive\Documents\digital living certificate\.venv\Scripts\python.exe" -m flask --app app run --host 0.0.0.0 --port 5000 --debug --no-reload
