<#
.SYNOPSIS
    Первоначальная настройка окружения для AD Telegram Bot.
.DESCRIPTION
    Проверяет Python 3.11+, создаёт venv, устанавливает зависимости,
    создаёт необходимые директории, проверяет модуль ActiveDirectory.
.NOTES
    Запускать из обычного PowerShell (права администратора не обязательны,
    но рекомендуются для установки модуля ActiveDirectory).
#>

[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RequiredPythonMajor = 3
$RequiredPythonMinor = 11

function Write-Step {
    param([string]$Message)
    Write-Host "`n>>> $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Write-Host "    [OK] $Message" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Message)
    Write-Host "    [!]  $Message" -ForegroundColor Yellow
}

function Write-Fail {
    param([string]$Message)
    Write-Host "    [X]  $Message" -ForegroundColor Red
}

$hasErrors = $false

try {
    Write-Host '============================================='
    Write-Host '  AD Bot -- Первоначальная настройка'
    Write-Host '============================================='
    Write-Host "Корень проекта: $ProjectRoot"

    # ── 1. Проверка Python ───────────────────────────────────────
    Write-Step 'Проверка Python'

    $pythonCmd = $null
    foreach ($candidate in @('python', 'python3', 'py')) {
        $found = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($found) {
            $pythonCmd = $candidate
            break
        }
    }

    if (-not $pythonCmd) {
        Write-Fail "Python не найден в PATH."
        Write-Host "    Установите Python 3.11+ с https://www.python.org/downloads/" -ForegroundColor Yellow
        Write-Host "    Или через winget: winget install Python.Python.3.12" -ForegroundColor Yellow
        $hasErrors = $true
    }
    else {
        # Получаем версию
        $versionOutput = & $pythonCmd --version 2>&1
        $versionString = ($versionOutput -replace 'Python\s+', '').Trim()
        $versionParts  = $versionString.Split('.')
        $major = [int]$versionParts[0]
        $minor = [int]$versionParts[1]

        if ($major -lt $RequiredPythonMajor -or ($major -eq $RequiredPythonMajor -and $minor -lt $RequiredPythonMinor)) {
            Write-Fail "Python $versionString найден, но требуется >= $RequiredPythonMajor.$RequiredPythonMinor"
            $hasErrors = $true
        }
        else {
            Write-Ok "Python $versionString ($pythonCmd)"
        }
    }

    # ── 2. Создание виртуального окружения ───────────────────────
    Write-Step 'Виртуальное окружение (venv)'

    $venvDir    = Join-Path $ProjectRoot 'venv'
    $venvPython = Join-Path $venvDir 'Scripts\python.exe'
    $venvPip    = Join-Path $venvDir 'Scripts\pip.exe'

    if (Test-Path $venvPython) {
        Write-Ok "venv уже существует: $venvDir"
    }
    else {
        if ($hasErrors) {
            Write-Warn 'Пропускаем создание venv из-за ошибок выше.'
        }
        else {
            Write-Host '    Создание виртуального окружения...'
            & $pythonCmd -m venv $venvDir
            if ($LASTEXITCODE -ne 0) {
                Write-Fail 'Не удалось создать venv.'
                $hasErrors = $true
            }
            else {
                Write-Ok "venv создан: $venvDir"
            }
        }
    }

    # ── 3. Установка зависимостей ────────────────────────────────
    Write-Step 'Установка зависимостей из requirements.txt'

    $requirementsFile = Join-Path $ProjectRoot 'requirements.txt'

    if (-not (Test-Path $requirementsFile)) {
        Write-Fail "Файл не найден: $requirementsFile"
        $hasErrors = $true
    }
    elseif (-not (Test-Path $venvPip)) {
        Write-Warn 'pip не найден -- пропускаем установку зависимостей.'
    }
    else {
        Write-Host '    Обновление pip...'
        & $venvPython -m pip install --upgrade pip --quiet
        Write-Host '    Установка пакетов...'
        & $venvPython -m pip install -r $requirementsFile --quiet
        if ($LASTEXITCODE -ne 0) {
            Write-Fail 'Ошибка при установке зависимостей.'
            $hasErrors = $true
        }
        else {
            Write-Ok 'Все зависимости установлены.'
        }
    }

    # ── 4. Создание директории data/ ─────────────────────────────
    Write-Step 'Создание директории data/'

    $dataDir    = Join-Path $ProjectRoot 'data'
    $dataLogDir = Join-Path $ProjectRoot 'data\logs'

    foreach ($dir in @($dataDir, $dataLogDir)) {
        if (-not (Test-Path $dir)) {
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
            Write-Ok "Создана: $dir"
        }
        else {
            Write-Ok "Уже существует: $dir"
        }
    }

    # ── 5. Проверка модуля ActiveDirectory ───────────────────────
    Write-Step 'Проверка модуля ActiveDirectory для PowerShell'

    $adModule = Get-Module -ListAvailable -Name ActiveDirectory -ErrorAction SilentlyContinue
    if ($adModule) {
        Write-Ok "Модуль ActiveDirectory доступен (v$($adModule.Version))"
    }
    else {
        Write-Warn 'Модуль ActiveDirectory НЕ установлен.'
        Write-Host '    Для установки (от администратора):' -ForegroundColor Yellow
        Write-Host '      Windows Server:  Install-WindowsFeature RSAT-AD-PowerShell' -ForegroundColor Yellow
        Write-Host '      Windows 10/11:   Add-WindowsCapability -Online -Name Rsat.ActiveDirectory.DS-LDS.Tools~~~~0.0.1.0' -ForegroundColor Yellow
        # Не считаем это фатальной ошибкой -- бот может работать без AD для тестирования
    }

    # ── 6. Файл .env ────────────────────────────────────────────
    Write-Step 'Настройка файла .env'

    $envFile     = Join-Path $ProjectRoot '.env'
    $envExample  = Join-Path $ProjectRoot '.env.example'

    if (Test-Path $envFile) {
        Write-Ok ".env уже существует."
    }
    elseif (Test-Path $envExample) {
        Copy-Item -Path $envExample -Destination $envFile
        Write-Ok ".env создан из .env.example"
        Write-Warn "ОБЯЗАТЕЛЬНО отредактируйте .env и укажите реальные значения!"
    }
    else {
        Write-Fail "Ни .env, ни .env.example не найдены."
        $hasErrors = $true
    }

    # ── Итог ─────────────────────────────────────────────────────
    Write-Host ''
    Write-Host '============================================='
    if ($hasErrors) {
        Write-Host '  Настройка завершена с ОШИБКАМИ.' -ForegroundColor Red
        Write-Host '  Исправьте проблемы выше и запустите скрипт повторно.' -ForegroundColor Red
    }
    else {
        Write-Host '  Настройка завершена успешно!' -ForegroundColor Green
        Write-Host ''
        Write-Host 'Следующие шаги:' -ForegroundColor Yellow
        Write-Host '  1. Отредактируйте .env (если ещё не сделали)'
        Write-Host '  2. Тестовый запуск:'
        Write-Host "     cd $ProjectRoot"
        Write-Host '     .\venv\Scripts\Activate.ps1'
        Write-Host '     python -m bot.main'
        Write-Host '  3. Установка как службы:'
        Write-Host '     .\scripts\install_service.ps1  (от администратора)'
    }
    Write-Host '============================================='
}
catch {
    Write-Host ''
    Write-Error "КРИТИЧЕСКАЯ ОШИБКА: $_"
    Write-Host $_.ScriptStackTrace -ForegroundColor Red
    exit 1
}
