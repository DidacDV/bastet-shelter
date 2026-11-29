<#
.SYNOPSIS
    Runs the backend locally with Postgres and the Grafana telemetry stack.

.EXAMPLE
    ./scripts/dev.ps1               # start (rebuilds the backend image if it changed)
    ./scripts/dev.ps1 -Seed         # start and load the demo data
    ./scripts/dev.ps1 -NoTelemetry  # start without Grafana
    ./scripts/dev.ps1 logs          # follow the backend logs
    ./scripts/dev.ps1 down          # stop everything, keeping the data
#>
param(
    [ValidateSet("up", "down", "logs", "ps")]
    [string]$Command = "up",
    [switch]$Seed,
    [switch]$NoTelemetry
)

$root = Split-Path -Parent $PSScriptRoot

$composeFiles = @("-f", "$root/docker-compose.yml")
# `down` always includes telemetry so the Grafana container is stopped even when started separately.
if (-not $NoTelemetry -or $Command -eq "down") {
    $composeFiles += @("-f", "$root/docker-compose.telemetry.yml")
}

function Invoke-Compose {
    docker compose @composeFiles @args
    if ($LASTEXITCODE -ne 0) { throw "docker compose $args failed (exit code $LASTEXITCODE)" }
}

docker info *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker isn't running. Start Docker Desktop and try again." }

switch ($Command) {
    "up" {
        Invoke-Compose up -d --build --wait --remove-orphans
        if ($Seed) { Invoke-Compose run --rm seed }

        $backendPort = if ($env:BACKEND_PORT) { $env:BACKEND_PORT } else { "8000" }
        Write-Host ""
        Write-Host "Backend: http://localhost:$backendPort/docs"
        if (-not $NoTelemetry) {
            Write-Host "Grafana: http://localhost:3000  (Explore > Loki > {service_name=`"bastet-backend`"})"
        }
        Write-Host "Logs:    ./scripts/dev.ps1 logs"
        Write-Host "Stop:    ./scripts/dev.ps1 down"
    }
    "down" { Invoke-Compose down --remove-orphans }
    "logs" { Invoke-Compose logs -f backend }
    "ps"   { Invoke-Compose ps }
}
