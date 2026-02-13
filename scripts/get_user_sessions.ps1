param(
    [Parameter(Mandatory = $true)]
    [string]$Username,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    # Verify user exists
    $user = Get-ADUser @srvParam -Identity $Username -Properties Name, SamAccountName
    if (-not $user) {
        throw "User '$Username' not found"
    }

    $sessions = @()

    # Method 1: Check domain controllers for logon events (Event 4624)
    # Limit to first 2 DCs and 25 events each for speed
    $dcs = Get-ADDomainController @srvParam -Filter * |
        Select-Object -ExpandProperty HostName -First 2

    foreach ($dc in $dcs) {
        try {
            $events = Get-WinEvent -ComputerName $dc -FilterHashtable @{
                LogName   = 'Security'
                Id        = 4624
                StartTime = (Get-Date).AddHours(-12)
            } -MaxEvents 25 -ErrorAction SilentlyContinue |
                Where-Object {
                    $_.Properties[5].Value -eq $Username -and
                    $_.Properties[8].Value -in @(2, 7, 10, 11)
                } |
                Select-Object -First 5

            foreach ($e in $events) {
                $logonType = switch ($e.Properties[8].Value) {
                    2  { "Console" }
                    7  { "Unlock" }
                    10 { "RDP" }
                    11 { "Cached" }
                    default { "Type $($e.Properties[8].Value)" }
                }

                $workstation = $e.Properties[11].Value
                $sourceIP = $e.Properties[18].Value

                # Avoid duplicates by workstation+logontype
                $key = "$workstation|$logonType"
                $existing = $sessions | Where-Object { "$($_.Computer)|$($_.LogonType)" -eq $key }
                if (-not $existing) {
                    $sessions += @{
                        Computer  = if ($workstation) { $workstation } else { "N/A" }
                        SourceIP  = if ($sourceIP -and $sourceIP -ne "-") { $sourceIP } else { "N/A" }
                        LogonType = $logonType
                        LogonTime = $e.TimeCreated.ToString("yyyy-MM-dd HH:mm:ss")
                        State     = "Active"
                        DC        = $dc
                    }
                }
            }
        }
        catch {
            continue
        }
    }

    $result = @{
        success = $true
        data    = @{
            Login    = $Username
            UserName = $user.Name
            Sessions = $sessions
            Count    = $sessions.Count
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
