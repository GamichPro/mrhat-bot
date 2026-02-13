param(
    [Parameter(Mandatory = $true)]
    [string]$ComputerName,

    [string]$LogName = "System",

    [int]$MaxEvents = 30,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    # Critical Event IDs to monitor
    # System: 1074 (restart), 6006 (clean shutdown), 6008 (unexpected shutdown),
    #         41 (kernel power), 7031/7034 (service crash), 1001 (bugcheck/BSOD)
    # Security: 4625 (failed logon), 4720 (user created), 4726 (user deleted),
    #           4732 (member added to group), 4756 (member added to universal group)
    # Application: 1000/1001 (app crash)

    $criticalIDs = @(41, 1001, 1074, 6006, 6008, 7031, 7034, 1000, 4625, 4720, 4726, 4732, 4756)

    $ping = Test-Connection -ComputerName $ComputerName -Count 1 -Quiet -ErrorAction SilentlyContinue
    if (-not $ping) {
        throw "Server '$ComputerName' is not reachable"
    }

    $events = @()

    # Get from System log
    try {
        $sysEvents = Get-WinEvent -ComputerName $ComputerName -FilterHashtable @{
            LogName = 'System'
            Level   = @(1, 2, 3)  # Critical, Error, Warning
        } -MaxEvents $MaxEvents -ErrorAction SilentlyContinue

        foreach ($e in $sysEvents) {
            $events += @{
                TimeCreated = $e.TimeCreated.ToString("yyyy-MM-dd HH:mm:ss")
                Id          = $e.Id
                Level       = $e.LevelDisplayName
                LogName     = "System"
                Source      = $e.ProviderName
                Message     = if ($e.Message.Length -gt 200) { $e.Message.Substring(0, 200) + "..." } else { $e.Message }
                IsCritical  = $criticalIDs -contains $e.Id
            }
        }
    }
    catch {}

    # Get from Application log
    try {
        $appEvents = Get-WinEvent -ComputerName $ComputerName -FilterHashtable @{
            LogName = 'Application'
            Level   = @(1, 2)  # Critical, Error
        } -MaxEvents 15 -ErrorAction SilentlyContinue

        foreach ($e in $appEvents) {
            $events += @{
                TimeCreated = $e.TimeCreated.ToString("yyyy-MM-dd HH:mm:ss")
                Id          = $e.Id
                Level       = $e.LevelDisplayName
                LogName     = "Application"
                Source      = $e.ProviderName
                Message     = if ($e.Message.Length -gt 200) { $e.Message.Substring(0, 200) + "..." } else { $e.Message }
                IsCritical  = $criticalIDs -contains $e.Id
            }
        }
    }
    catch {}

    # Get from Security log (failed logons etc.)
    try {
        $secEvents = Get-WinEvent -ComputerName $ComputerName -FilterHashtable @{
            LogName = 'Security'
            Id      = @(4625, 4720, 4726, 4732, 4756)
        } -MaxEvents 10 -ErrorAction SilentlyContinue

        foreach ($e in $secEvents) {
            $events += @{
                TimeCreated = $e.TimeCreated.ToString("yyyy-MM-dd HH:mm:ss")
                Id          = $e.Id
                Level       = $e.LevelDisplayName
                LogName     = "Security"
                Source      = $e.ProviderName
                Message     = if ($e.Message.Length -gt 200) { $e.Message.Substring(0, 200) + "..." } else { $e.Message }
                IsCritical  = $true
            }
        }
    }
    catch {}

    # Sort all events by time descending
    $events = $events | Sort-Object { [DateTime]$_.TimeCreated } -Descending | Select-Object -First $MaxEvents

    $result = @{
        success = $true
        data    = @{
            ComputerName = $ComputerName
            Events       = $events
            Count        = $events.Count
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
