# 一键复现 Flask 实证分析（Windows PowerShell）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\run_flask_analysis.ps1
param(
    [string]$FlaskRepo = "work\flask",
    [string]$WorkDir = "work\flask-evotrace"
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

python -m pip install -e ".[dev]"
if (-not (Test-Path (Join-Path $FlaskRepo ".git"))) {
    New-Item -ItemType Directory -Force -Path (Split-Path $FlaskRepo) | Out-Null
    git clone https://github.com/pallets/flask.git $FlaskRepo
}
evotrace run-all --repo $FlaskRepo --package flask --workdir $WorkDir --force
evotrace info --db (Join-Path $WorkDir "evotrace.db")
