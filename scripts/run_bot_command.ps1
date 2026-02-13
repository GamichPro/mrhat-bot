param(
    [Parameter(Mandatory = $true)]
    [string]$BotDir,

    [Parameter(Mandatory = $true)]
    [string]$BotCommand
)

$ErrorActionPreference = "Stop"

try {
    if (-not (Test-Path $BotDir)) {
        throw "Bot directory not found: $BotDir"
    }

    # Execute command in bot directory, capture output
    $pinfo = New-Object System.Diagnostics.ProcessStartInfo
    $pinfo.FileName = "cmd.exe"
    $pinfo.Arguments = "/c cd /d `"$BotDir`" && $BotCommand"
    $pinfo.WorkingDirectory = $BotDir
    $pinfo.RedirectStandardOutput = $true
    $pinfo.RedirectStandardError = $true
    $pinfo.UseShellExecute = $false
    $pinfo.CreateNoWindow = $true
    $pinfo.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $pinfo.StandardErrorEncoding = [System.Text.Encoding]::UTF8

    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $pinfo
    $process.Start() | Out-Null

    $stdout = $process.StandardOutput.ReadToEnd()
    $stderr = $process.StandardError.ReadToEnd()

    if (-not $process.WaitForExit(30000)) {
        try { $process.Kill() } catch {}
        throw "Command timed out after 30 seconds"
    }

    $output = $stdout.Trim()
    if ($stderr.Trim()) {
        $output += "`n[stderr] " + $stderr.Trim()
    }

    $result = @{
        success = $true
        data    = @{
            Output   = if ($output) { $output } else { "(no output)" }
            ExitCode = $process.ExitCode
        }
        error   = $null
    }
}
catch {
    $result = @{
        success = $false
        data    = $null
        error   = $_.Exception.Message
    }
}

$result | ConvertTo-Json -Depth 5 -Compress
