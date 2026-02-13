param(
    [Parameter(Mandatory=$true)]
    [string]$ComputerName,
    [Parameter(Mandatory=$true)]
    [string]$PrinterName
)

$ErrorActionPreference = "Stop"

try {
    $jobs = Get-PrintJob -ComputerName $ComputerName -PrinterName $PrinterName | Sort-Object Id

    $items = @()
    foreach ($j in $jobs) {
        $items += @{
            Id            = $j.Id
            DocumentName  = $j.DocumentName
            UserName      = $j.UserName
            SubmittedTime = if ($j.SubmittedTime) { $j.SubmittedTime.ToString("yyyy-MM-dd HH:mm:ss") } else { $null }
            TotalPages    = $j.TotalPages
            PagesPrinted  = $j.PagesPrinted
            Size          = $j.Size
            JobStatus     = $j.JobStatus
        }
    }

    $result = @{
        success = $true
        data    = @{
            Jobs  = $items
            Count = $items.Count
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
