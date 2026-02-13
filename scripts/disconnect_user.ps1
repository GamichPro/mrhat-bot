param(
    [Parameter(Mandatory = $true)]
    [string]$ComputerName,

    [Parameter(Mandatory = $true)]
    [string]$Username,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    if (-not $ComputerName -or -not $Username) {
        throw "ComputerName and Username are required"
    }

    # Find user's session ID on the target server
    $queryResult = query user /server:$ComputerName 2>&1
    $sessionId = $null

    if ($queryResult) {
        foreach ($line in $queryResult) {
            if ($line -match "\b$([regex]::Escape($Username))\b") {
                # Parse session ID from query user output
                # Format: USERNAME  SESSIONNAME  ID  STATE  IDLE TIME  LOGON TIME
                if ($line -match '\s+(\d+)\s+(Active|Disc)') {
                    $sessionId = $Matches[1]
                    break
                }
            }
        }
    }

    if (-not $sessionId) {
        throw "Session for user '$Username' not found on $ComputerName"
    }

    # Logoff the session
    logoff $sessionId /server:$ComputerName

    $result = @{
        success = $true
        data    = @{
            ComputerName = $ComputerName
            Username     = $Username
            SessionId    = $sessionId
            Message      = "User '$Username' disconnected from $ComputerName (session $sessionId)"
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
