param(
    [Parameter(Mandatory = $true)]
    [string]$ComputerName,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    # Validate the computer exists in AD
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $computer = Get-ADComputer @srvParam -Identity $ComputerName -Properties Name
    if (-not $computer) {
        throw "Server '$ComputerName' not found in Active Directory"
    }

    # Test connectivity first
    $ping = Test-Connection -ComputerName $ComputerName -Count 1 -Quiet -ErrorAction SilentlyContinue
    if (-not $ping) {
        throw "Server '$ComputerName' is not reachable (offline or firewall)"
    }

    # Restart the computer
    Restart-Computer -ComputerName $ComputerName -Force -ErrorAction Stop

    $result = @{
        success = $true
        data    = @{
            ComputerName = $ComputerName
            Message      = "Restart command sent successfully"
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
