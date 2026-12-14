# Windows only. Keep the generated database password bound to the current user via DPAPI.
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot/.."
if (Test-Path .tools/bin/uv.exe) { $env:PATH="$PWD\.tools\bin;$env:PATH" }
New-Item -ItemType Directory -Force .cache | Out-Null
$secretPath = Join-Path $PWD '.cache/pg-demo.xml'
if (-not (Test-Path $secretPath)) {
    $password = ConvertTo-SecureString ([guid]::NewGuid().ToString('N')) -AsPlainText -Force
    [pscredential]::new('postgres',$password) | Export-Clixml -LiteralPath $secretPath
}
$env:DB_PASSWORD = (Import-Clixml -LiteralPath $secretPath).GetNetworkCredential().Password
$env:MQ_PASSWORD = [guid]::NewGuid().ToString('N')
$env:DATABASE_URL="postgresql+psycopg://postgres:$($env:DB_PASSWORD)@127.0.0.1:15439/rca"
$env:MODE='demo'
$env:SANDBOX='docker'
$env:OPA_URL='http://127.0.0.1:18182'
$env:BROKER_URL=''
$env:MONITORS='{}'
$env:S3_BUCKET=''
$env:MODEL_PROVIDER='rules'
$env:EMBEDDING_PROVIDER='ollama'
$env:EMBEDDING_MODEL='bge-m3'
$env:OLLAMA_URL='http://127.0.0.1:11434'
$env:ARTIFACT_DIR='.cache/pg-objects'
$env:RERANK_URL=''
$env:OPENSEARCH_URL=''
$env:REDIS_URL=''
if (Test-Path .cache/reranker/model_quantized.onnx) { $env:RERANK_DIR='.cache/reranker' }
docker compose -p rca-local -f docker-compose.yml -f infrastructure/docker/local.yml up -d --wait postgres opa
if ($LASTEXITCODE) { throw 'Failed to start database and policy service' }
uv sync --frozen --extra inference
if ($LASTEXITCODE) { throw 'Dependency installation failed' }
.\.venv\Scripts\alembic.exe upgrade head
if ($LASTEXITCODE) { throw 'Migration failed' }
docker build -t rca-fixture:1 sandbox_templates/database_storage_failure
if ($LASTEXITCODE) { throw 'Fixture build failed' }
if (-not (Test-Path frontend/dist/index.html)) {
    npm.cmd --prefix frontend ci
    if ($LASTEXITCODE) { throw 'Install failed' }
    npm.cmd --prefix frontend run build
    if ($LASTEXITCODE) { throw 'Build failed' }
}
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010
