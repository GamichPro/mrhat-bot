param(
    [string]$ComputerName = "",
    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    if (-not $ComputerName) {
        throw "ComputerName is required"
    }

    $sessions = @()

    # Method 1: query user via remote command
    try {
        $queryResult = query user /server:$ComputerName 2>&1
        if ($queryResult -and $queryResult.Count -gt 1) {
            # Skip header line
            for ($i = 1; $i -lt $queryResult.Count; $i++) {
                $line = $queryResult[$i]
                if (-not $line -or $line.Trim() -eq "") { continue }

                # Parse fixed-width columns from "query user" output
                # USERNAME  SESSIONNAME  ID  STATE  IDLE TIME  LOGON TIME
                $username = $line.Substring(1, 20).Trim()
                $sessionName = ""
                $state = ""
                $idleTime = ""
                $logonTime = ""

                if ($line.Length -ge 23) {
                    $sessionName = $line.Substring(22, 19).Trim()
                }
                if ($line.Length -ge 46) {
                    $state = $line.Substring(46, 8).Trim()
                }
                if ($line.Length -ge 54) {
                    $idleTime = $line.Substring(54, 11).Trim()
                }
                if ($line.Length -ge 65) {
                    $logonTime = $line.Substring(65).Trim()
                }

                $sessions += @{
                    Username    = $username
                    Session     = $sessionName
                    State       = $state
                    IdleTime    = $idleTime
                    LogonTime   = $logonTime
                }
            }
        }
    }
    catch {
        # query user may fail if server is unreachable or no sessions
        # Try alternative: Get-CimInstance
        try {
            $cimSessions = Get-CimInstance -ClassName Win32_LogonSession -ComputerName $ComputerName -ErrorAction Stop |
                Where-Object { $_.LogonType -eq 2 -or $_.LogonType -eq 10 }

            foreach ($s in $cimSessions) {
                $userObj = Get-CimAssociatedInstance -InputObject $s -ResultClassName Win32_Account -ComputerName $ComputerName -ErrorAction SilentlyContinue
                if ($userObj) {
                    $sessions += @{
                        Username    = $userObj.Name
                        Session     = if ($s.LogonType -eq 10) { "RDP" } else { "Console" }
                        State       = "Active"
                        IdleTime    = ""
                        LogonTime   = if ($s.StartTime) { $s.StartTime.ToString("yyyy-MM-dd HH:mm:ss") } else { "" }
                    }
                }
            }
        }
        catch {
            # Both methods failed
            throw "Cannot connect to $ComputerName : $($_.Exception.Message)"
        }
    }

    $result = @{
        success = $true
        data    = @{
            ComputerName = $ComputerName
            Sessions     = $sessions
            Count        = $sessions.Count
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
