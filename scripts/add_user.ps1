param(
    [Parameter(Mandatory = $true)]
    [string]$Username,

    [Parameter(Mandatory = $true)]
    [string]$FirstName,

    [Parameter(Mandatory = $true)]
    [string]$LastName,

    [Parameter(Mandatory = $true)]
    [string]$Password,

    [Parameter(Mandatory = $true)]
    [string]$OUPath,

    [Parameter(Mandatory = $false)]
    [string]$Email = "",

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $securePassword = ConvertTo-SecureString $Password -AsPlainText -Force

    $params = @{
        SamAccountName    = $Username
        UserPrincipalName = "$Username@$((Get-ADDomain @srvParam).DNSRoot)"
        Name              = "$FirstName $LastName"
        GivenName         = $FirstName
        Surname           = $LastName
        DisplayName       = "$FirstName $LastName"
        AccountPassword   = $securePassword
        Enabled           = $true
        Path              = $OUPath
        ChangePasswordAtLogon = $true
    }

    if ($Email -ne "") {
        $params["EmailAddress"] = $Email
    }

    New-ADUser @srvParam @params

    $createdUser = Get-ADUser @srvParam -Identity $Username -Properties Name, SamAccountName, EmailAddress, DistinguishedName

    $data = @{
        Name              = $createdUser.Name
        SamAccountName    = $createdUser.SamAccountName
        Email             = $createdUser.EmailAddress
        DistinguishedName = $createdUser.DistinguishedName
    }

    $result = @{
        success = $true
        data    = $data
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
