$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $Python = if ($env:MIGRADOR_PYTHON) { $env:MIGRADOR_PYTHON } else { '.\.venv\Scripts\python.exe' }
    & npm --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo compilar la interfaz.' }
    if (Get-Command magick -ErrorAction SilentlyContinue) {
        & magick -background none static/pf-icon.svg -define icon:auto-resize=256,128,64,48,32,16 packaging/migrador.ico
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo generar el icono.' }
    }
    & $Python -m PyInstaller --noconfirm --clean packaging/migrador.spec
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo empaquetar la aplicación.' }
} finally {
    Pop-Location
}
