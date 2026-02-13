param(
    [Parameter(Mandatory = $true)]
    [string]$ComputerName,

    [Parameter(Mandatory = $true)]
    [string]$Command,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    # Validate the computer exists in AD
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $computer = Get-ADComputer @srvParam -Identity $ComputerName -Properties Name -ErrorAction SilentlyContinue
    if (-not $computer) {
        throw "Server '$ComputerName' not found in Active Directory"
    }

    # Test connectivity first
    $ping = Test-Connection -ComputerName $ComputerName -Count 1 -Quiet -ErrorAction SilentlyContinue
    if (-not $ping) {
        throw "Server '$ComputerName' is not reachable (offline or firewall)"
    }

    # Execute command remotely via WinRM
    $scriptBlock = [ScriptBlock]::Create($Command)

    $output = Invoke-Command -ComputerName $ComputerName -ScriptBlock $scriptBlock -ErrorAction Stop 2>&1

    # Convert output to string
    $outputStr = $output | Out-String

    # Trim and limit output length
    $outputStr = $outputStr.Trim()
    if ($outputStr.Length -gt 3500) {
        $outputStr = $outputStr.Substring(0, 3500) + "`n... (output truncated)"
    }

    $result = @{
        success = $true
        data    = @{
            ComputerName = $ComputerName
            Command      = $Command
            Output       = $outputStr
        }
        error   = $null
    }
}
catch {
    $result = @{
        success = $false
        data    = @{
            ComputerName = $ComputerName
            Command      = $Command
            Output       = $null
        }
        error   = $_.Exception.Message
    }
}

$result | ConvertTo-Json -Depth 5 -Compress
