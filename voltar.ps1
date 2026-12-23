# Portao - volta para a versao anterior SEM precisar abrir o Portao. Rode como ADMINISTRADOR:
#   .\voltar.ps1
# (funciona de qualquer pasta: ele acha a instalacao em C:\Program Files\Portao)
#Requires -RunAsAdministrator
$ErrorActionPreference = "Stop"
$dest = Join-Path $env:ProgramFiles "Portao"

function Read-Ptr([string]$f) {
    if (Test-Path $f) { return ([string](Get-Content $f -Raw)).Trim() }
    return ""
}

$cur  = Read-Ptr (Join-Path $dest "current.txt")
$prev = Read-Ptr (Join-Path $dest "previous.txt")
if (-not $prev -or -not (Test-Path (Join-Path $dest "versions\$prev\portao\__init__.py"))) {
    Write-Host "Nao ha versao anterior guardada. Para reinstalar uma versao, rode o instalar.ps1 dela." -ForegroundColor Red
    exit 1
}

Write-Host "Voltando da versao $cur para a $prev ..." -ForegroundColor Cyan
Stop-ScheduledTask -TaskName "PortaoGuard" -ErrorAction SilentlyContinue
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -in @("pythonw", "python") } | ForEach-Object {
    $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$($_.Id)" -ErrorAction SilentlyContinue).CommandLine
    if ($cmd -like "*portao_*" -or $cmd -like "*-m portao*") { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
}
Set-Content -Path (Join-Path $dest "previous.txt") -Value $cur  -Encoding ASCII
Set-Content -Path (Join-Path $dest "current.txt")  -Value $prev -Encoding ASCII
Start-ScheduledTask -TaskName "PortaoGuard"

Write-Host "Pronto: agora e a versao $prev (a $cur ficou guardada como anterior)." -ForegroundColor Green
Write-Host "Para abrir a janela, use o atalho 'Portao - Liberar'. Para desfazer a volta, rode este script de novo."
