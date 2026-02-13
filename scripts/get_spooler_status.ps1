param(
    [Parameter(Mandatory = $true)]
    [string]$ComputerName,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $computer = Get-ADComputer @srvParam -Identity $ComputerName -Properties Name
    if (-not $computer) {
        throw "Server '$ComputerName' not found in Active Directory"
    }

    $ping = Test-Connection -ComputerName $ComputerName -Count 1 -Quiet -ErrorAction SilentlyContinue
    if (-not $ping) {
        throw "Server '$ComputerName' is not reachable (offline or firewall)"
    }

    $remoteResult = Invoke-Command -ComputerName $ComputerName -ScriptBlock {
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
