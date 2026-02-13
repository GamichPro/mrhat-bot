param(
    [Parameter(Mandatory=$true)]
    [string]$ComputerName
)

$ErrorActionPreference = "Stop"

try {
    $printers = Get-Printer -ComputerName $ComputerName | Sort-Object Name

    $items = @()
    foreach ($p in $printers) {
        $jobsCount = 0
        try {
            $jobsCount = (Get-PrintJob -ComputerName $ComputerName -PrinterName $p.Name | Measure-Object).Count
        } catch {
            $jobsCount = 0
        }

        $items += @{
            Name         = $p.Name
            ShareName    = $p.ShareName
            DriverName   = $p.DriverName
            PortName     = $p.PortName
            Location     = $p.Location
            Comment      = $p.Comment
            Shared       = $p.Shared
            Published    = $p.Published
            WorkOffline  = $p.WorkOffline
            PrinterStatus= $p.PrinterStatus
            Jobs         = $jobsCount
        }
    }

    $result = @{
        success = $true
        data    = @{
            Printers = $items
            Count    = $items.Count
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

$result | ConvertTo-Json -Depth 6 -Compress
