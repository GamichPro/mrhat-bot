param(
    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $computers = Get-ADComputer @srvParam -Filter "OperatingSystem -like '*Server*'" `
        -Properties Name, OperatingSystem, Enabled, IPv4Address, LastLogonDate, Description |
        Sort-Object Name |
        Select-Object -First 50

    $serversList = @()
    foreach ($c in $computers) {
        $serversList += @{
            Name            = $c.Name
            OperatingSystem = $c.OperatingSystem
            Enabled         = $c.Enabled
            IPv4Address     = $c.IPv4Address
            LastLogonDate   = if ($c.LastLogonDate) { $c.LastLogonDate.ToString("yyyy-MM-dd HH:mm:ss") } else { $null }
            Description     = $c.Description
        }
    }

    $result = @{
        success = $true
        data    = @{
            Servers = $serversList
            Count   = $serversList.Count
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
