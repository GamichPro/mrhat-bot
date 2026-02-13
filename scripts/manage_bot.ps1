param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("status", "start", "stop", "restart")]
    [string]$Action,

    [Parameter(Mandatory = $true)]
    [string]$BotName,

    [Parameter(Mandatory = $true)]
    [string]$BotDir,

    [string]$BotScript = "bot.py"
)

$ErrorActionPreference = "Stop"
# Path to the companion bot control script (customize for your deployment)
$ControlScript = Join-Path $PSScriptRoot "tegridy_farms_control.ps1"

if (-not (Test-Path $ControlScript)) {
    @{ success = $false; data = $null; error = "Control script not found: $ControlScript" } | ConvertTo-Json -Depth 6 -Compress
    exit 1
}

try {
    $raw = & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $ControlScript `
        -Action $Action `
        -BotName $BotName `
        -BotDir $BotDir `
        -BotScript $BotScript 2>&1

    $text = ($raw | ForEach-Object { $_.ToString() }) -join "`n"
    $parsed = $null

    if ($text) {
        $lines = $text -split "`r?`n"
        [array]::Reverse($lines)
        foreach ($line in $lines) {
            $trim = $line.Trim()
            if (-not $trim) { continue }
            if ($trim.StartsWith("{") -and $trim.EndsWith("}")) {
                try {
                    $parsed = $trim | ConvertFrom-Json
                    break
                }
                catch {
                }
            }
        }
    }

    if ($parsed -ne $null) {
        $parsed | ConvertTo-Json -Depth 6 -Compress
    }
    else {
        @{ success = $false; data = $null; error = "Failed to parse control output: $text" } | ConvertTo-Json -Depth 6 -Compress
        exit 1
    }
}
catch {
    @{ success = $false; data = $null; error = $_.Exception.Message } | ConvertTo-Json -Depth 6 -Compress
    exit 1
}
