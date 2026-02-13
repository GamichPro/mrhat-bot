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

    $computer = Get-ADComputer @srvParam -Identity $ComputerName -Properties Name, OperatingSystem, Enabled, IPv4Address, LastLogonDate, Description, DistinguishedName, DNSHostName
    if (-not $computer) {
        throw "Computer '$ComputerName' not found in Active Directory"
    }

    $result = @{
        success = $true
        data    = @{
            Name              = $computer.Name
            DNSHostName       = $computer.DNSHostName
            OperatingSystem   = $computer.OperatingSystem
            Enabled           = $computer.Enabled
            IPv4Address       = $computer.IPv4Address
            LastLogonDate     = if ($computer.LastLogonDate) { $computer.LastLogonDate.ToString("yyyy-MM-dd HH:mm:ss") } else { $null }
            Description       = $computer.Description
            DistinguishedName = $computer.DistinguishedName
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
