param(
    [Parameter(Mandatory=$true)]
    [string]$ComputerName,
    [Parameter(Mandatory=$true)]
    [int]$JobId
)

$ErrorActionPreference = "Stop"

try {
    Remove-PrintJob -ComputerName $ComputerName -ID $JobId -ErrorAction Stop

    $result = @{
        success = $true
        data    = @{ Removed = $JobId }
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

$result | ConvertTo-Json -Depth 4 -Compress
