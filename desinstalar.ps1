# Portao - desinstalador. Rode no PowerShell como ADMINISTRADOR.
#Requires -RunAsAdministrator
$ErrorActionPreference = "Continue"
$dest = Join-Path $env:ProgramFiles "Portao"
$data = Join-Path $env:ProgramData "Portao"
$priv = Join-Path $dest "python"

Stop-ScheduledTask -TaskName "PortaoGuard" -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName "PortaoGuard" -Confirm:$false -ErrorAction SilentlyContinue
Remove-ItemProperty -Path "HKLM:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "Portao" -ErrorAction SilentlyContinue
Remove-Item (Join-Path $env:PUBLIC "Desktop\Portao - Liberar.lnk") -ErrorAction SilentlyContinue
Get-Process pythonw -ErrorAction SilentlyContinue | ForEach-Object {
    $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$($_.Id)" -ErrorAction SilentlyContinue).CommandLine
    if ($cmd -like "*portao_*") { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
}

# Tira o bloqueio de sites do arquivo hosts (senao ele continuaria la)
$py = $null
$cands = @((Join-Path $priv "python.exe"))
$cands += @(Get-ChildItem "$env:ProgramFiles\Python*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
$cands += @(Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\*\python.exe", "$env:LOCALAPPDATA\Python\*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
foreach ($c in $cands) { if ($c -and (Test-Path -LiteralPath $c)) { $py = $c; break } }
$curv = ""
if (Test-Path (Join-Path $dest "current.txt")) { $curv = ([string](Get-Content (Join-Path $dest "current.txt") -Raw)).Trim() }
$vdir = Join-Path $dest "versions\$curv"
if ($py -and $curv -and (Test-Path (Join-Path $vdir "portao"))) {
    Push-Location $vdir
    & $py -c "from portao import osops; print('hosts alterado:', osops.apply_hosts([])); osops.flush_dns()"
    Pop-Location
} else {
    Write-Host "Aviso: confira o arquivo C:\Windows\System32\drivers\etc\hosts e apague o trecho entre as linhas '# >>> PORTAO' e '# <<< PORTAO'." -ForegroundColor Yellow
}

Remove-Item $dest -Recurse -Force -ErrorAction SilentlyContinue
if ((Read-Host "Apagar tambem a configuracao e o historico em $data ? (s/N)") -eq "s") {
    Remove-Item $data -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Host "Portao removido." -ForegroundColor Green
