#requires -Version 5.1
<#
.SYNOPSIS
    Tareas de desarrollo del chatbot FormuFacil.

.DESCRIPTION
    Atajos para lint, verificacion de tipos, pruebas y contenedores.
    Poetry no esta en el PATH de esta maquina, por eso se invoca con `python -m poetry`.

.PARAMETER Task
    install | lint | format | typecheck | test | test-unit | test-integration | test-golden |
    check | check-db | db-upgrade | db-check | db-revision | check-azure | check-llm |
    check-agente | check-memoria | indexar-catalogo | informe-calidad | run | compose-up |
    compose-down | compose-build | compose-all | smoke

.EXAMPLE
    .\tasks.ps1 check
    .\tasks.ps1 check-db
    .\tasks.ps1 compose-all
    .\tasks.ps1 smoke
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet(
        'install', 'lint', 'format', 'typecheck', 'test', 'test-unit', 'test-integration',
        'test-golden', 'check', 'check-db', 'db-upgrade', 'db-check', 'db-revision',
        'check-azure', 'check-llm', 'check-agente', 'check-memoria', 'indexar-catalogo',
        'informe-calidad', 'run', 'compose-up', 'compose-down', 'compose-build', 'compose-all',
        'smoke'
    )]
    [string]$Task = 'check',

    # Mensaje de la revision de Alembic (`db-revision`).
    [string]$Arguments = '',

    [string]$Python = 'python'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Set-Location -LiteralPath $PSScriptRoot

function Invoke-Poetry {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    & $Python -m poetry @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "poetry $($Arguments -join ' ') fallo con codigo $LASTEXITCODE"
    }
}

function Invoke-Lint {
    Invoke-Poetry run ruff check .
    Invoke-Poetry run ruff format --check .
}

function Invoke-Typecheck {
    Invoke-Poetry run mypy
}

function Invoke-Tests {
    Invoke-Poetry run pytest
}

switch ($Task) {
    'install'          { Invoke-Poetry install --with dev,vector }
    'lint'             { Invoke-Lint }
    'format'           { Invoke-Poetry run ruff format . }
    'typecheck'        { Invoke-Typecheck }
    'test'             { Invoke-Tests }
    'test-unit'        { Invoke-Poetry run pytest -m unit }
    'test-integration' { Invoke-Poetry run pytest -m integration }
    'test-golden'      { Invoke-Poetry run pytest -m golden -q -s }
    'check' {
        Invoke-Lint
        Invoke-Typecheck
        Invoke-Tests
        Write-Host 'Todo en verde.' -ForegroundColor Green
    }
    'check-db'    { Invoke-Poetry run python -m scripts.check_db }
    'db-upgrade'  { Invoke-Poetry run alembic upgrade head }
    'db-check'    { Invoke-Poetry run alembic check }
    'db-revision' { Invoke-Poetry run alembic revision --autogenerate -m $Arguments }
    'check-azure' { Invoke-Poetry run python -m scripts.check_azure }
    'check-memoria' { Invoke-Poetry run python -m scripts.check_memoria --prueba-escritura }
    # Indexa el catálogo de campos en Qdrant (Fase 6). Incremental: repetirlo no cuesta nada.
    'indexar-catalogo' { Invoke-Poetry run python -m scripts.indexar_catalogo }
    # Informe de calidad desde la auditoría y los mensajes (T7.2).
    'informe-calidad' { Invoke-Poetry run python -m scripts.informe_calidad }
    'run'         { Invoke-Poetry run uvicorn app.main:app --reload --port 8000 }
    'compose-up'  { docker compose up -d postgres qdrant }
    'compose-down' { docker compose down }
    # Construye la imagen y levanta el stack completo (postgres + qdrant + chatbot).
    'compose-build' { docker compose build chatbot }
    'compose-all' { docker compose up -d --build }
    # Prueba de humo contra una API en marcha (contenedor o local).
    'smoke'       { Invoke-Poetry run python -m scripts.smoke_api }
}
