<#
.SYNOPSIS
    Мониторинг состояния службы ADBot и связанной инфраструктуры.
.DESCRIPTION
    Проверяет статус службы, размер лог-файлов, доступность AD,
    выводит последние записи лога. Может использоваться интерактивно
    или в Task Scheduler для периодических проверок.
.PARAMETER ServiceName
    Имя службы Windows (по умолчанию ADBot).
.PARAMETER TailLines
    Количество последних строк лога для вывода (по умолчанию 30).
.PARAMETER AlertLogSizeMB
    Порог размера лог-файла в МБ для предупреждения (по умолчанию 100).
.PARAMETER Silent
    Подавляет вывод в консоль; только записывает в EventLog при проблемах.
.EXAMPLE
    .\monitoring.ps1
    .\monitoring.ps1 -TailLines 100
    .\monitoring.ps1 -Silent   # для запуска из планировщика
#>

[CmdletBinding()]
param(
    [string]$ServiceName    = 'ADBot',
    [int]$TailLines         = 30,
    [int]$AlertLogSizeMB    = 100,
    [switch]$Silent
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$LogDir      = Join-Path $ProjectRoot 'data\logs'
$StdoutLog   = Join-Path $LogDir 'service_stdout.log'
$StderrLog   = Join-Path $LogDir 'service_stderr.log'
$BotLog      = Join-Path $ProjectRoot 'data\bot.log'
$EventSource = 'ADBot-Monitor'

# ── Вспомогательные функции ──────────────────────────────────────

# Регистрируем источник событий (однократно, требует админ-прав)
try {
    if (-not [System.Diagnostics.EventLog]::SourceExists($EventSource)) {
        [System.Diagnostics.EventLog]::CreateEventSource($EventSource, 'Application')
    }
}
catch {
    # Нет прав на создание источника -- не критично
}

$problems = [System.Collections.ArrayList]::new()

function Write-Status {
    param(
        [string]$Label,
        [string]$Value,
        [ValidateSet('OK','WARN','FAIL')]
        [string]$Status = 'OK'
    )
    if ($Silent) { return }
    $color = switch ($Status) {
        'OK'   { 'Green'  }
        'WARN' { 'Yellow' }
        'FAIL' { 'Red'    }
    }
    $icon = switch ($Status) {
        'OK'   { '[OK]  ' }
        'WARN' { '[!]   ' }
        'FAIL' { '[X]   ' }
    }
    Write-Host "  $icon" -ForegroundColor $color -NoNewline
    Write-Host "$Label`: " -NoNewline
    Write-Host $Value -ForegroundColor $color
}

function Format-FileSize {
    param([long]$Bytes)
    if     ($Bytes -ge 1GB) { return '{0:N2} GB' -f ($Bytes / 1GB) }
    elseif ($Bytes -ge 1MB) { return '{0:N2} MB' -f ($Bytes / 1MB) }
    elseif ($Bytes -ge 1KB) { return '{0:N2} KB' -f ($Bytes / 1KB) }
    else                    { return "$Bytes B" }
}

# ── Начало проверки ──────────────────────────────────────────────

if (-not $Silent) {
    Write-Host ''
    Write-Host '============================================='
    Write-Host '  ADBot -- Отчёт мониторинга'
    Write-Host "  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
    Write-Host '============================================='
}

# ── 1. Статус службы ─────────────────────────────────────────────

if (-not $Silent) { Write-Host "`n--- Служба ---" -ForegroundColor Cyan }

$service = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if (-not $service) {
    Write-Status 'Служба' "НЕ НАЙДЕНА ($ServiceName)" -Status FAIL
    [void]$problems.Add("Служба '$ServiceName' не найдена.")
}
else {
    if ($service.Status -eq 'Running') {
        Write-Status 'Статус' 'Работает' -Status OK
    }
    else {
        Write-Status 'Статус' "$($service.Status)" -Status FAIL
        [void]$problems.Add("Служба '$ServiceName' не запущена (Status: $($service.Status)).")
    }
    Write-Status 'Тип запуска' "$($service.StartType)"

    # PID и потребление памяти
    try {
        $wmiService = Get-CimInstance -ClassName Win32_Service -Filter "Name='$ServiceName'" -ErrorAction SilentlyContinue
        if ($wmiService -and $wmiService.ProcessId -gt 0) {
            $process = Get-Process -Id $wmiService.ProcessId -ErrorAction SilentlyContinue
            if ($process) {
                Write-Status 'PID' "$($process.Id)"
                Write-Status 'Память' (Format-FileSize $process.WorkingSet64)
                Write-Status 'CPU (сек)' "$([math]::Round($process.TotalProcessorTime.TotalSeconds, 1))"
                Write-Status 'Время работы' "$((Get-Date) - $process.StartTime | ForEach-Object { '{0}д {1}ч {2}м' -f $_.Days, $_.Hours, $_.Minutes })"
            }
        }
    }
    catch {
        Write-Status 'Детали процесса' 'Нет данных' -Status WARN
    }
}

# ── 2. Размеры лог-файлов ───────────────────────────────────────

if (-not $Silent) { Write-Host "`n--- Лог-файлы ---" -ForegroundColor Cyan }

$logFiles = @(
    @{ Name = 'stdout (NSSM)'; Path = $StdoutLog }
    @{ Name = 'stderr (NSSM)'; Path = $StderrLog }
    @{ Name = 'bot.log';       Path = $BotLog     }
)

foreach ($log in $logFiles) {
    if (Test-Path $log.Path) {
        $file = Get-Item $log.Path
        $sizeMB = [math]::Round($file.Length / 1MB, 2)
        $sizeFormatted = Format-FileSize $file.Length
        $lastWrite = $file.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')

        if ($sizeMB -ge $AlertLogSizeMB) {
            Write-Status $log.Name "$sizeFormatted (последняя запись: $lastWrite)" -Status WARN
            [void]$problems.Add("Лог '$($log.Name)' превышает ${AlertLogSizeMB} МБ ($sizeFormatted).")
        }
        else {
            Write-Status $log.Name "$sizeFormatted (последняя запись: $lastWrite)" -Status OK
        }
    }
    else {
        Write-Status $log.Name 'Файл не найден' -Status WARN
    }
}

# ── 3. Доступность Active Directory ─────────────────────────────

if (-not $Silent) { Write-Host "`n--- Active Directory ---" -ForegroundColor Cyan }

# Загружаем .env для получения AD_SERVER
$envFile = Join-Path $ProjectRoot '.env'
$adServer = $null
if (Test-Path $envFile) {
    $envContent = Get-Content $envFile -ErrorAction SilentlyContinue
    foreach ($line in $envContent) {
        if ($line -match '^\s*AD_SERVER\s*=\s*(.+)$') {
            $adServer = $Matches[1].Trim()
            break
        }
    }
}

if ($adServer) {
    Write-Status 'Контроллер домена' $adServer

    # Проверка сетевой доступности (LDAP порт 389)
    try {
        $tcpResult = Test-NetConnection -ComputerName $adServer -Port 389 -WarningAction SilentlyContinue -InformationLevel Quiet
        if ($tcpResult) {
            Write-Status 'LDAP (389)' 'Доступен' -Status OK
        }
        else {
            Write-Status 'LDAP (389)' 'Недоступен' -Status FAIL
            [void]$problems.Add("Контроллер домена $adServer недоступен на порту 389 (LDAP).")
        }
    }
    catch {
        Write-Status 'LDAP (389)' "Ошибка проверки: $_" -Status FAIL
        [void]$problems.Add("Ошибка проверки AD: $_")
    }

    # Проверка через AD-модуль
    $adModule = Get-Module -ListAvailable -Name ActiveDirectory -ErrorAction SilentlyContinue
    if ($adModule) {
        Write-Status 'Модуль AD' "v$($adModule.Version)" -Status OK
        try {
            Import-Module ActiveDirectory -ErrorAction Stop
            $dc = Get-ADDomainController -Server $adServer -ErrorAction Stop
            Write-Status 'DC ответ' "$($dc.HostName) -- $($dc.Site)" -Status OK
        }
        catch {
            Write-Status 'DC ответ' "Ошибка: $_" -Status FAIL
            [void]$problems.Add("AD-запрос к $adServer не удался: $_")
        }
    }
    else {
        Write-Status 'Модуль AD' 'Не установлен' -Status WARN
    }
}
else {
    Write-Status 'AD_SERVER' 'Не задан в .env' -Status WARN
}

# ── 4. Дисковое пространство ────────────────────────────────────

if (-not $Silent) { Write-Host "`n--- Дисковое пространство ---" -ForegroundColor Cyan }

$drive = (Resolve-Path $ProjectRoot).Drive
if ($drive) {
    $disk = Get-PSDrive -Name $drive.Name -ErrorAction SilentlyContinue
    if ($disk -and $disk.Free) {
        $freeGB    = [math]::Round($disk.Free / 1GB, 1)
        $totalGB   = [math]::Round(($disk.Used + $disk.Free) / 1GB, 1)
        $pctFree   = [math]::Round(($disk.Free / ($disk.Used + $disk.Free)) * 100, 1)
        $status    = if ($pctFree -lt 10) { 'FAIL' } elseif ($pctFree -lt 20) { 'WARN' } else { 'OK' }
        Write-Status "Диск $($drive.Name):" "$freeGB GB свободно из $totalGB GB ($pctFree%)" -Status $status
        if ($pctFree -lt 10) {
            [void]$problems.Add("Мало места на диске $($drive.Name): -- $freeGB GB ($pctFree%).")
        }
    }
}

# ── 5. Последние записи лога ─────────────────────────────────────

if (-not $Silent) {
    Write-Host "`n--- Последние $TailLines строк лога ---" -ForegroundColor Cyan

    $primaryLog = if (Test-Path $BotLog) { $BotLog } elseif (Test-Path $StdoutLog) { $StdoutLog } else { $null }
    if ($primaryLog) {
        Write-Host "  Источник: $primaryLog" -ForegroundColor DarkGray
        Write-Host ''
        Get-Content -Path $primaryLog -Tail $TailLines -ErrorAction SilentlyContinue | ForEach-Object {
            # Подсветка ошибок
            if ($_ -match 'ERROR|CRITICAL|Exception|Traceback') {
                Write-Host "  $_" -ForegroundColor Red
            }
            elseif ($_ -match 'WARNING|WARN') {
                Write-Host "  $_" -ForegroundColor Yellow
            }
            else {
                Write-Host "  $_"
            }
        }
    }
    else {
        Write-Host '  Лог-файлы не найдены.' -ForegroundColor Yellow
    }
}

# ── Итог и запись в EventLog ─────────────────────────────────────

if (-not $Silent) {
    Write-Host ''
    Write-Host '============================================='
}

if ($problems.Count -gt 0) {
    if (-not $Silent) {
        Write-Host "  ОБНАРУЖЕНО ПРОБЛЕМ: $($problems.Count)" -ForegroundColor Red
        foreach ($p in $problems) {
            Write-Host "    - $p" -ForegroundColor Red
        }
        Write-Host '============================================='
    }

    # Запись в системный Event Log
    $eventMessage = "ADBot Monitor -- обнаружены проблемы:`n`n" + ($problems -join "`n")
    try {
        Write-EventLog -LogName Application -Source $EventSource -EventId 5001 `
            -EntryType Warning -Message $eventMessage
    }
    catch {
        # Нет прав на запись в EventLog -- не критично
    }

    exit 1
}
else {
    if (-not $Silent) {
        Write-Host '  Все проверки пройдены.' -ForegroundColor Green
        Write-Host '============================================='
    }
    exit 0
}
