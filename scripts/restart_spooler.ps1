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

    # Use Invoke-Command (WinRM) for reliable remote service restart
    $remoteResult = Invoke-Command -ComputerName $ComputerName -ScriptBlock {
        $svc = Get-Service -Name Spooler -ErrorAction Stop
        Restart-Service -Name Spooler -Force -ErrorAction Stop
        Start-Sleep -Seconds 2
        $svc = Get-Service -Name Spooler -ErrorAction Stop
        return @{
            ServiceName = $svc.Name
            Status      = $svc.Status.ToString()
            DisplayName = $svc.DisplayName
        }
    } -ErrorAction Stop

    $result = @{
        success = $true
        data    = @{
            ComputerName = $ComputerName
            ServiceName  = "Spooler"
            DisplayName  = $remoteResult.DisplayName
            Status       = $remoteResult.Status
            Message      = "Print Spooler service restarted successfully"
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
