# Instalador global de Cremy para Windows (PowerShell)
# Uso:
#   .\scripts\install.ps1
#   .\scripts\install.ps1 -Dev

param(
    [switch]$Dev
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoDir = (Resolve-Path (Join-Path $ScriptDir "..")).Path

Write-Host "==> Instalando Cremy desde: $RepoDir" -ForegroundColor Cyan

# 1. Usar uv si está disponible (recomendado)
if (Get-Command uv -ErrorAction SilentlyContinue) {
    Write-Host "==> Instalando globalmente con uv tool..." -ForegroundColor Green
    if ($Dev) {
        uv tool install --force --editable $RepoDir
    } else {
        uv tool install --force $RepoDir
    }
    Write-Host "==> ¡Listo! Abre una nueva terminal y ejecuta 'cremy --help' o 'cremy env'." -ForegroundColor Green
    exit 0
}

# 2. Usar pipx si está disponible
if (Get-Command pipx -ErrorAction SilentlyContinue) {
    Write-Host "==> Instalando globalmente con pipx..." -ForegroundColor Green
    if ($Dev) {
        pipx install --force --editable $RepoDir
    } else {
        pipx install --force $RepoDir
    }
    Write-Host "==> ¡Listo! Ejecuta 'cremy --help' o 'cremy env'." -ForegroundColor Green
    exit 0
}

# 3. Respaldo con venv dedicado en %LOCALAPPDATA%\cremy-venv
$VenvDir = Join-Path $env:LOCALAPPDATA "cremy-venv"
$ScriptsDir = Join-Path $VenvDir "Scripts"
$PythonExe = Join-Path $ScriptsDir "python.exe"
$PipExe = Join-Path $ScriptsDir "pip.exe"

Write-Host "==> Creando entorno virtual aislado en $VenvDir..." -ForegroundColor Cyan
if (-not (Test-Path $PythonExe)) {
    python -m venv $VenvDir
}

& $PipExe install --upgrade pip setuptools
if ($Dev) {
    & $PipExe install --upgrade -e $RepoDir
} else {
    & $PipExe install --upgrade $RepoDir
}

# Agregar Scripts al PATH de usuario si no está presente
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($UserPath -notlike "*$ScriptsDir*") {
    $NewPath = if ([string]::IsNullOrWhiteSpace($UserPath)) { $ScriptsDir } else { "$UserPath;$ScriptsDir" }
    [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
    Write-Host "==> Se agregó '$ScriptsDir' al PATH del usuario." -ForegroundColor Yellow
    Write-Host "    Reinicia tu terminal para que el comando 'cremy' esté disponible." -ForegroundColor Yellow
}

Write-Host "==> ¡Listo! Ejecuta 'cremy --help' o 'cremy env' desde cualquier carpeta." -ForegroundColor Green
