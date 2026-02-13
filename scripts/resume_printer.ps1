param(
    [Parameter(Mandatory=$true)]
    [string]$ComputerName,
    [Parameter(Mandatory=$true)]
    [string]$PrinterName
)

$ErrorActionPreference = "Stop"

try {
    Resume-Printer -ComputerName $ComputerName -Name $PrinterName -ErrorAction Stop

    $result = @{
        success = $true
        data    = @{ Resumed = $PrinterName }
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
