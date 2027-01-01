$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$envPath = Join-Path $root '.env'
$authPath = Join-Path $root '.htpasswd'
$credPath = Join-Path $root '.admin-credentials'
function New-RandomSecret {
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
}
if (Test-Path $envPath) {
    $contents = [IO.File]::ReadAllText($envPath)
    if ($contents -notmatch '(?m)^ADMIN_API_TOKEN=[A-Za-z0-9_-]{32,}\r?$') {
        $token = New-RandomSecret
        if ($contents -match '(?m)^ADMIN_API_TOKEN=') {
            $contents = [regex]::Replace($contents, '(?m)^ADMIN_API_TOKEN=[^\r\n]*', "ADMIN_API_TOKEN=$token")
        } else {
            $contents = $contents.TrimEnd("`r", "`n") + "`nADMIN_API_TOKEN=$token`n"
        }
        [IO.File]::WriteAllText($envPath, $contents)
        Write-Host 'Added a private admin API token to the existing .env.'
    } else {
        Write-Host 'Local credentials and admin API token already exist; leaving them unchanged.'
    }
    if ($contents -notmatch '(?m)^DELIVERY_ENCRYPTION_KEY=[A-Za-z0-9_-]{32,}\r?$') {
        $deliveryKey = New-RandomSecret
        if ($contents -match '(?m)^DELIVERY_ENCRYPTION_KEY=') {
            $contents = [regex]::Replace($contents, '(?m)^DELIVERY_ENCRYPTION_KEY=[^\r\n]*', "DELIVERY_ENCRYPTION_KEY=$deliveryKey")
        } else {
            $contents = $contents.TrimEnd("`r", "`n") + "`nDELIVERY_ENCRYPTION_KEY=$deliveryKey`n"
        }
        [IO.File]::WriteAllText($envPath, $contents)
        Write-Host 'Added a private delivery encryption key to the existing .env.'
    }
    exit 0
}
if ((Test-Path $authPath) -or (Test-Path $credPath)) {
    throw 'Existing admin credentials found without .env. Restore .env before initialization.'
}
$dbBytes = New-Object byte[] 24
$adminBytes = New-Object byte[] 24
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($dbBytes)
$rng.GetBytes($adminBytes)
$rng.Dispose()
$dbPassword = [Convert]::ToBase64String($dbBytes).TrimEnd('=').Replace('+','-').Replace('/','_')
$adminPassword = [Convert]::ToBase64String($adminBytes).TrimEnd('=').Replace('+','-').Replace('/','_')
$adminApiToken = New-RandomSecret
$deliveryKey = New-RandomSecret
$shaProvider = [System.Security.Cryptography.SHA1]::Create()
$sha = $shaProvider.ComputeHash([Text.Encoding]::UTF8.GetBytes($adminPassword))
$shaProvider.Dispose()
$hash = [Convert]::ToBase64String($sha)
[IO.File]::WriteAllText($envPath, "POSTGRES_PASSWORD=$dbPassword`nADMIN_API_TOKEN=$adminApiToken`nDELIVERY_ENCRYPTION_KEY=$deliveryKey`nAPP_ENV=development`nPUBLIC_PORT=8097`nSYNC_STALE_SECONDS=600`nTELEGRAM_API_ID=`nTELEGRAM_API_HASH=`nTELEGRAM_EXPECTED_OWNER_ID=`nTELEGRAM_SUPPLIER_PEER_ID=`nTELEGRAM_SUPPLIER_NAME=`nTELEGRAM_ALLOWED_MENU_LABELS=`nSUPPLIER_PERMISSION_CONFIRMED=false`nSYNC_ENABLED=false`nSYNC_INTERVAL_SECONDS=300`n")
[IO.File]::WriteAllText($authPath, "admin:{SHA}$hash`n")
[IO.File]::WriteAllText($credPath, "Username: admin`nPassword: $adminPassword`nURL: http://localhost:8097`n")
Write-Host "Created .env, .htpasswd, and .admin-credentials in $root"
