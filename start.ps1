# Keep this launcher ASCII-only for Windows PowerShell 5.1 compatibility.
# Use the project virtual environment for dependency checks and startup.
param([ValidateRange(1024,65535)][int]$Port = 8787)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
# Create the virtual environment only when it is missing.
if (-not (Test-Path '.venv/Scripts/python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed.' }
}
# Install locked dependencies if a required module is missing.
& '.venv/Scripts/python.exe' -c "import importlib.util,sys; sys.exit(not all(importlib.util.find_spec(m) for m in ['fastapi','uvicorn','multipart','httpx','pymupdf','pdfplumber','PIL','docx','openpyxl','rank_bm25']))"
if ($LASTEXITCODE -ne 0) {
    & '.venv/Scripts/python.exe' -m pip install -r requirements-lock.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
# serve.py binds an available port and prints the actual URL.
& '.venv/Scripts/python.exe' serve.py --port $Port
if ($LASTEXITCODE -ne 0) { throw 'Server stopped with an error. See the message above.' }
