$ErrorActionPreference='Stop'
Set-Location "$PSScriptRoot/.."
if (Test-Path .tools/bin/uv.exe) { $env:PATH="$PWD\.tools\bin;$env:PATH" }
uv sync --frozen
if ($LASTEXITCODE) { throw "Python dependency setup failed" }
npm.cmd --prefix frontend ci
if ($LASTEXITCODE) { throw "Node dependency setup failed" }
npm.cmd --prefix frontend run build
if ($LASTEXITCODE) { throw "Frontend build failed" }
docker build -t rca-fixture:1 sandbox_templates/database_storage_failure
if ($LASTEXITCODE) { throw "Fixture build failed" }
$env:MODE="demo"
if (-not $env:DATABASE_URL) { $env:DATABASE_URL="sqlite:///rca.db" }
if ($env:DATABASE_URL.StartsWith('postgresql')) {
  uv run --frozen alembic upgrade head
  if ($LASTEXITCODE) { throw "Migration failed" }
}
$env:SANDBOX="docker"
uv run --frozen uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
