[CmdletBinding()]
param(
    [string]$LanAddress,
    [switch]$SkipAdmin
)

$ErrorActionPreference = 'Stop'

function New-HexSecret([int]$Length) {
    $bytes = New-Object byte[] $Length
    $random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $random.GetBytes($bytes) }
    finally { $random.Dispose() }
    return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}

function Invoke-Compose {
    & docker compose --env-file .env @args
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Compose failed with exit code $LASTEXITCODE."
    }
}

Push-Location -LiteralPath $PSScriptRoot
$previousEnvFile = $env:LUMILEARN_ENV_FILE
try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw 'Install and start Docker Desktop with Linux containers before running this installer.'
    }
    & docker compose version | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose is unavailable. Update or repair Docker Desktop.' }
    $containerType = & docker info --format '{{.OSType}}'
    if ($LASTEXITCODE -ne 0 -or $containerType -ne 'linux') {
        throw 'Start Docker Desktop and switch it to Linux containers.'
    }

    if ($LanAddress) {
        $privateIP = '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)'
        $octet = '(0|[1-9][0-9]{0,2})'
        if ($LanAddress -notmatch "^$octet\.$octet\.$octet\.$octet$" -or
            $LanAddress -notmatch $privateIP -or
            @($LanAddress.Split('.') | Where-Object { [int]$_ -gt 255 }).Count -gt 0) {
            throw 'Enter a private IPv4 address assigned to this Docker host.'
        }
    }

    if (-not (Test-Path -LiteralPath .env)) {
        $site = if ($LanAddress) { $LanAddress } else { 'localhost' }
        $bindIP = if ($LanAddress) { $LanAddress } else { '127.0.0.1' }
        $payload = @"
SITE_ADDRESS=$site
PUBLIC_BASE_URL=https://$site
DJANGO_ALLOWED_HOSTS=$site
LUMILEARN_BIND_IP=$bindIP
LUMILEARN_CADDY_TLS="tls internal"
DJANGO_SECRET_KEY=$(New-HexSecret 48)
POSTGRES_DB=lumilearn
POSTGRES_USER=lumilearn
POSTGRES_PASSWORD=$(New-HexSecret 32)
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
"@
        $envPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath('.env')
        $stream = [System.IO.File]::Open($envPath, [System.IO.FileMode]::CreateNew)
        try {
            $bytes = [System.Text.Encoding]::UTF8.GetBytes($payload + [Environment]::NewLine)
            $stream.Write($bytes, 0, $bytes.Length)
        } finally {
            $stream.Dispose()
        }
        Write-Output 'Created .env for this installation.'
    } else {
        Write-Output 'Using the existing .env and its network settings.'
    }

    $env:LUMILEARN_ENV_FILE = '.env'
    Invoke-Compose up -d --build --wait --wait-timeout 180
    $checkAdmin = 'from apps.accounts.models import User; raise SystemExit(0 if User.objects.filter(is_superuser=True, is_active=True).exists() else 3)'
    & docker compose --env-file .env exec -T web python manage.py shell --no-imports -c $checkAdmin
    switch ($LASTEXITCODE) {
        0 { Write-Output 'An active administrator is already configured.' }
        3 {
            if ($SkipAdmin -or [Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {
                Write-Output 'Create the administrator with: docker compose exec web python manage.py createsuperuser'
            } else {
                Invoke-Compose exec web python manage.py createsuperuser
            }
        }
        default { throw "Could not check administrator accounts (exit code $LASTEXITCODE)." }
    }

    & docker compose --env-file .env exec -T caddy test -f /data/caddy/pki/authorities/local/root.crt
    if ($LASTEXITCODE -eq 0) {
        New-Item -ItemType Directory -Path .lumilearn -Force | Out-Null
        Invoke-Compose cp caddy:/data/caddy/pki/authorities/local/root.crt .lumilearn/caddy-root.crt
        Write-Output 'Trust the public certificate at .lumilearn/caddy-root.crt on devices that use this site.'
    }
    $url = Invoke-Compose exec -T web printenv PUBLIC_BASE_URL
    Write-Output "LumiLearn is running at $url"
    Write-Output 'Invitation links are available under course Enrolments. Configure SMTP if you want automatic email delivery.'
} finally {
    $env:LUMILEARN_ENV_FILE = $previousEnvFile
    Pop-Location
}
