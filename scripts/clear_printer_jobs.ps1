param(
    [Parameter(Mandatory=$true)]
    [string]$ComputerName,
    [Parameter(Mandatory=$true)]
    [string]$PrinterName
)

$ErrorActionPreference = "Stop"

try {
    $jobs = Get-PrintJob -ComputerName $ComputerName -PrinterName $PrinterName
    foreach ($j in $jobs) {
        try {
            Remove-PrintJob -ComputerName $ComputerName -PrinterName $PrinterName -ID $j.Id -ErrorAction Stop
        } catch {
        }
    }

    $result = @{
        success = $true
        data    = @{ Cleared = $jobs.Count }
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
