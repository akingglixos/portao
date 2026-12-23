# Portao - instalador para Windows 10/11.
# Rode no PowerShell como ADMINISTRADOR, dentro desta pasta:
#   Set-ExecutionPolicy -Scope Process Bypass
#   .\instalar.ps1
# Python em lugar incomum?   .\instalar.ps1 -Python "C:\caminho\python.exe"
#Requires -RunAsAdministrator
param([string]$Python = "")
$ErrorActionPreference = "Stop"
$src  = Split-Path -Parent $MyInvocation.MyCommand.Path
$dest = Join-Path $env:ProgramFiles "Portao"
$data = Join-Path $env:ProgramData "Portao"
$priv = Join-Path $dest "python"   # copia privada do Python, usada quando o Python instalado e so de um usuario

# ---------- funcoes para achar o Python ----------

# Devolve "" se o python.exe serve (3.9+ e com tkinter); senao, o motivo.
function Get-PyProblem([string]$exe) {
    if (-not $exe) { return "caminho vazio" }
    if (-not (Test-Path -LiteralPath $exe)) { return "arquivo nao existe" }
    if ($exe -like "*\WindowsApps\*") { return "e um atalho da Microsoft Store, nao o Python de verdade" }
    $ErrorActionPreference = "Continue"
    $txt = ""
    try {
        $txt = (& $exe -c "import sys; print('v=%d.%d' % sys.version_info[:2]); import tkinter; print('tk=ok')" 2>&1 | Out-String)
    } catch {
        return "nao consegui executar: $_"
    }
    $m = [regex]::Match($txt, "v=(\d+)\.(\d+)")
    if (-not $m.Success) { return "nao respondeu como Python" }
    $maj = [int]$m.Groups[1].Value
    $min = [int]$m.Groups[2].Value
    if ($maj -ne 3 -or $min -lt 9) { return "versao antiga demais (precisa 3.9 ou mais)" }
    if ($txt -notmatch "tk=ok") { return "sem tkinter (reinstale marcando 'tcl/tk and IDLE')" }
    return ""
}

# Pasta-base do Python (onde ficam python.exe, Lib, DLLs, tcl). Aceita argumentos extras, ex.: py -3.
function Get-BasePrefix([string]$exe, [string[]]$pre = @()) {
    $ErrorActionPreference = "Continue"
    try {
        $o = & $exe @pre -c "import sys; print(sys.base_prefix)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $o) { return ("$o").Trim() }
    } catch { }
    return ""
}

# Lista possiveis python.exe: instalacoes "para todos", registro, PATH, launcher py e pastas padrao do usuario.
function Get-PythonCandidates {
    $ErrorActionPreference = "Continue"
    $c = New-Object System.Collections.Generic.List[string]
    foreach ($pat in @("$env:ProgramFiles\Python*\python.exe", "$env:SystemDrive\Python*\python.exe")) {
        Get-ChildItem -Path $pat -ErrorAction SilentlyContinue | ForEach-Object { $c.Add($_.FullName) }
    }
    foreach ($root in @("HKLM:\SOFTWARE\Python\PythonCore", "HKLM:\SOFTWARE\WOW6432Node\Python\PythonCore")) {
        Get-ChildItem $root -ErrorAction SilentlyContinue | ForEach-Object {
            $ip = Get-ItemProperty -Path ($_.PSPath + "\InstallPath") -ErrorAction SilentlyContinue
            if ($ip) {
                if ($ip.ExecutablePath) { $c.Add($ip.ExecutablePath) }
                elseif ($ip.'(default)') { $c.Add((Join-Path $ip.'(default)' "python.exe")) }
            }
        }
    }
    foreach ($n in "python", "python3") {
        $cmd = Get-Command $n -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd -and $cmd.Source -notlike "*\WindowsApps\*") {   # o atalho da Store abriria a loja
            $p = Get-BasePrefix $cmd.Source
            if ($p) { $c.Add((Join-Path $p "python.exe")) }
        }
    }
    # "py -0p" so lista (nunca instala nem pergunta nada), e funciona no launcher antigo e no novo
    $pyl = Get-Command py -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pyl) {
        try {
            $out = (& $pyl.Source "-0p" 2>$null | Out-String)
            foreach ($m in [regex]::Matches($out, "[A-Za-z]:\\[^\r\n]*?python\.exe")) { $c.Add($m.Value.Trim()) }
        } catch { }
    }
    foreach ($root in @("$env:LOCALAPPDATA\Programs\Python", "$env:LOCALAPPDATA\Python")) {
        Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue | ForEach-Object { $c.Add((Join-Path $_.FullName "python.exe")) }
    }
    return $c | Select-Object -Unique
}

# Um usuario comum consegue executar o Python que esta nessa pasta?
function Test-ReadableByEveryone([string]$p) {
    foreach ($root in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, (Join-Path $env:SystemDrive "Python"))) {
        if ($root -and $p.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}

function Read-Ptr([string]$f) {
    if (Test-Path $f) { return ([string](Get-Content $f -Raw)).Trim() }
    return ""
}

# ---------- instalacao ----------
Write-Host ""
Write-Host "=== Portao: instalacao ===" -ForegroundColor Cyan
Stop-ScheduledTask -TaskName "PortaoGuard" -ErrorAction SilentlyContinue
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -in @("pythonw", "python") } | ForEach-Object {
    $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$($_.Id)" -ErrorAction SilentlyContinue).CommandLine
    if ($cmd -like "*portao_*" -or $cmd -like "*-m portao*") { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
}

# 1) Achar um Python 3.9+ com tkinter
Write-Host "Procurando o Python..."
$cands = @()
if ($Python) { $cands += $Python }
$cands += (Join-Path $priv "python.exe")
$cands += @(Get-PythonCandidates)
$py = $null
$tried = @()
foreach ($c in ($cands | Where-Object { $_ } | Select-Object -Unique)) {
    $why = Get-PyProblem $c
    if (-not $why) { $py = $c; break }
    if ($why -ne "arquivo nao existe" -or $c -eq $Python) { $tried += "  $c : $why" }
}
if (-not $py) {
    Write-Host ""
    Write-Host "Nao encontrei um Python 3.9 ou mais novo, com tkinter, neste computador." -ForegroundColor Red
    if ($tried.Count) {
        Write-Host "O que encontrei e nao serviu:"
        $tried | ForEach-Object { Write-Host $_ }
    }
    Write-Host ""
    Write-Host "Como resolver (escolha um):"
    Write-Host " A) Em python.org/downloads abra a pagina da versao 3.14 ou 3.15, role ate 'Files' e baixe"
    Write-Host "    'Windows installer (64-bit)'. Deixe 'tcl/tk and IDLE' marcado e marque 'Install Python for all users'."
    Write-Host " B) Se voce usa o 'Python install manager' (o download padrao do site): rode 'py install 3.14' e este instalador de novo."
    Write-Host " C) Se o Python esta em outro lugar:  .\instalar.ps1 -Python ""C:\caminho\python.exe"""
    exit 1
}

# Python so do usuario (ex.: Python install manager): copia para uma pasta que todos os usuarios conseguem executar
if (-not (Test-ReadableByEveryone $py)) {
    $prefix = Get-BasePrefix $py
    if (-not $prefix) { $prefix = Split-Path $py }
    Write-Host "O Python encontrado e so do seu usuario:"
    Write-Host "  $py"
    Write-Host "Copiando para $priv (pode levar um minuto)..."
    if (Test-Path $priv) { Remove-Item $priv -Recurse -Force }
    New-Item -ItemType Directory -Path $priv -Force | Out-Null
    Copy-Item -Path (Join-Path $prefix "*") -Destination $priv -Recurse -Force
    $py = Join-Path $priv "python.exe"
    $why = Get-PyProblem $py
    if ($why) {
        Write-Host "A copia do Python nao funcionou ($why). Use a opcao A: instalador tradicional, para todos os usuarios." -ForegroundColor Red
        exit 1
    }
}
$pyw = Join-Path (Split-Path $py) "pythonw.exe"
Write-Host "Python: $py" -ForegroundColor Green

# 2) Copiar o programa para Arquivos de Programas (so administradores podem alterar la).
#    Cada versao fica em versions\X.Y.Z; current.txt aponta a ativa e previous.txt a anterior (para voltar).
$verMatch = Select-String -Path (Join-Path $src "portao\__init__.py") -Pattern '__version__\s*=\s*"(\d+\.\d+\.\d+)"'
if (-not $verMatch) { Write-Host "Nao consegui ler a versao em portao\__init__.py." -ForegroundColor Red; exit 1 }
$ver  = $verMatch.Matches[0].Groups[1].Value
$vdir = Join-Path $dest "versions\$ver"
New-Item -ItemType Directory -Path $vdir -Force | Out-Null
if (Test-Path (Join-Path $vdir "portao")) { Remove-Item (Join-Path $vdir "portao") -Recurse -Force }
Copy-Item (Join-Path $src "portao") $vdir -Recurse -Force
Get-ChildItem $vdir -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $src "portao_ui.pyw"), (Join-Path $src "portao_guard.pyw"), (Join-Path $src "voltar.ps1") $dest -Force
Remove-Item (Join-Path $dest "portao") -Recurse -Force -ErrorAction SilentlyContinue   # layout antigo (versao 1.0.0)
$curFile  = Join-Path $dest "current.txt"
$prevFile = Join-Path $dest "previous.txt"
$old = Read-Ptr $curFile
if ($old -and ($old -ne $ver) -and (Test-Path (Join-Path $dest "versions\$old\portao"))) { Set-Content -Path $prevFile -Value $old -Encoding ASCII }
Set-Content -Path $curFile -Value $ver -Encoding ASCII
$keep = @($ver, (Read-Ptr $prevFile))
Get-ChildItem (Join-Path $dest "versions") -Directory | Where-Object { $keep -notcontains $_.Name } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "Versao instalada: $ver" -ForegroundColor Green

# 3) Pasta de dados (config, senha, estado): somente Administradores e SYSTEM
New-Item -ItemType Directory -Path $data -Force | Out-Null
& icacls $data /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" /grant:r "*S-1-5-18:(OI)(CI)F" | Out-Null

# 4) Senha do responsavel
$hasPw = (Test-Path (Join-Path $data "config.json")) -and (Select-String -Path (Join-Path $data "config.json") -Pattern '"hash"' -Quiet)
if ((-not $hasPw) -or ((Read-Host "Ja existe uma senha do responsavel. Trocar? (s/N)") -eq "s")) {
    Write-Host "Crie a senha do responsavel (a pessoa controlada NAO deve saber):" -ForegroundColor Yellow
    Push-Location $vdir
    & $py -m portao set-password
    $ok = $LASTEXITCODE
    Pop-Location
    if ($ok -ne 0) { Write-Host "Senha nao definida. Rode o instalador de novo." -ForegroundColor Red; exit 1 }
}

# 5) Servico: roda como SYSTEM a cada inicializacao e reinicia se cair
$act = New-ScheduledTaskAction -Execute $pyw -Argument ('"' + (Join-Path $dest "portao_guard.pyw") + '"') -WorkingDirectory $dest
$trg = New-ScheduledTaskTrigger -AtStartup
$pri = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
Register-ScheduledTask -TaskName "PortaoGuard" -Action $act -Trigger $trg -Principal $pri -Settings $set -Force | Out-Null
Start-ScheduledTask -TaskName "PortaoGuard"

# 6) Interface: abre sozinha quando qualquer usuario entra (chave em HKLM: so administradores alteram)
$run = "HKLM:\Software\Microsoft\Windows\CurrentVersion\Run"
Set-ItemProperty -Path $run -Name "Portao" -Value ('"' + $pyw + '" "' + (Join-Path $dest "portao_ui.pyw") + '"')

# 7) Atalho na area de trabalho de todos
$ws  = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path $env:PUBLIC "Desktop\Portao - Liberar.lnk"))
$lnk.TargetPath = $pyw
$lnk.Arguments  = '"' + (Join-Path $dest "portao_ui.pyw") + '"'
$lnk.WorkingDirectory = $dest
$lnk.Description = "Abrir o Portao"
$lnk.Save()

# 8) Conferir se o servico realmente subiu (e dizer o que olhar se nao)
Write-Host ""
Write-Host "Conferindo o servico..." -ForegroundColor Cyan
$task = Get-ScheduledTask -TaskName "PortaoGuard" -ErrorAction SilentlyContinue
if ($task) {
    Write-Host ("Tarefa PortaoGuard: " + $task.State) -ForegroundColor Green
} else {
    Write-Host "ATENCAO: a tarefa PortaoGuard nao foi encontrada logo depois de criada." -ForegroundColor Red
}
$up = $false
for ($i = 0; $i -lt 20; $i++) {
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $tcp.Connect("127.0.0.1", 47615)
        $tcp.Close()
        $up = $true
        break
    } catch {
        Start-Sleep -Seconds 1
    }
}
if ($up) {
    Write-Host "Servico respondendo na porta 47615." -ForegroundColor Green
} else {
    Write-Host "ATENCAO: o servico NAO respondeu em 20 segundos. O PC nao esta protegido." -ForegroundColor Red
    if ($task) {
        $ti = Get-ScheduledTaskInfo -TaskName "PortaoGuard" -ErrorAction SilentlyContinue
        if ($ti) { Write-Host ("Ultimo resultado da tarefa: " + $ti.LastTaskResult + " (0 = ok; 267009 = ainda rodando)") }
    }
    foreach ($name in @("supervisor.log", "guard.err", "guard.log")) {
        $f = Join-Path $data $name
        if (Test-Path -LiteralPath $f) {
            Write-Host ("--- " + $f + " (ultimas linhas) ---")
            Get-Content -LiteralPath $f -Tail 8 | ForEach-Object { Write-Host $_ }
        }
    }
    Write-Host "Copie esta tela e envie para quem cuida do Portao."
}
Push-Location $vdir
Write-Host ""
Write-Host "Estado do servico:" -ForegroundColor Cyan
& $py -m portao status
Pop-Location
Write-Host ""
Write-Host "Pronto. Abra o atalho 'Portao - Liberar', clique em 'Responsavel' e configure:" -ForegroundColor Green
Write-Host "usuario do Chess.com, chave da IA e a lista de programas/sites. Veja o LEIA-ME.md."
