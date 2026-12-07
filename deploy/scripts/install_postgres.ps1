# APIS HR portal: PostgreSQL 18 + pgvector install (blueprint section 16, runbook docs/devops/POSTGRES_MIGRATION_RUNBOOK.md section 1).
# Run elevated, from D:\APIS_DB_install with the installers downloaded there (pg18\, vs\, pgvector\). Idempotent: each
# step is skipped when already done. Passwords are generated into the secrets folder; none is printed or kept in the repo.
param([string]$Owner = [Security.Principal.WindowsIdentity]::GetCurrent().Name)

$ErrorActionPreference = 'Stop'
$root    = 'D:\APIS_DB_install'
$log     = Join-Path $root 'install.log'
$secrets = Join-Path $root 'secrets'
$pgHome  = 'C:\Program Files\PostgreSQL\18'
$pgData  = 'D:\PostgreSQL\18\data'
$walDir  = 'D:\PostgreSQL\18\wal_archive'
$service = 'postgresql-x64-18'
$vcvars  = 'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat'

function Write-Log([string]$m) { $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $m; Add-Content -Path $log -Value $line; Write-Host $line }
function New-Secret { $b = New-Object byte[] 30; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); ([Convert]::ToBase64String($b) -replace '[^A-Za-z0-9]', '').Substring(0, 32) }
function Get-Secret([string]$name) {
    $f = Join-Path $secrets $name
    if (-not (Test-Path $f)) { Set-Content -Path $f -Value (New-Secret) -NoNewline -Encoding ascii }
    (Get-Content -Path $f -Raw).Trim()
}

try {
    Write-Log "=== install start (owner $Owner)"

    # 0. Secrets folder: only the owner, SYSTEM and Administrators.
    New-Item -ItemType Directory -Force $secrets | Out-Null
    icacls $secrets /inheritance:r /grant:r "${Owner}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
    $su  = Get-Secret 'postgres_superuser.txt'
    $app = Get-Secret 'apis_app.txt'

    # 1. PostgreSQL server + command line tools.
    if (-not (Get-Service -Name $service -ErrorAction SilentlyContinue)) {
        Write-Log "1. installing PostgreSQL 18.7 (server, command line tools)"
        New-Item -ItemType Directory -Force (Split-Path $pgData) | Out-Null
        $pgArgs = @('--mode', 'unattended', '--unattendedmodeui', 'none', '--prefix', "`"$pgHome`"", '--datadir', "`"$pgData`"",
                  '--serverport', '5432', '--superpassword', $su, '--servicename', $service,
                  '--disable-components', 'pgAdmin,stackbuilder', '--enable_acledit', '1', '--create_shortcuts', '0')
        $p = Start-Process -FilePath (Join-Path $root 'pg18\postgresql-18.7-3-windows-x64.exe') -ArgumentList $pgArgs -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "PostgreSQL installer exit code $($p.ExitCode)" }
    } else { Write-Log "1. PostgreSQL service already present" }
    $psql = Join-Path $pgHome 'bin\psql.exe'
    if (-not (Test-Path $psql)) { throw "psql not found at $psql" }

    # 2. Visual Studio C++ Build Tools (for pgvector).
    if (-not (Test-Path $vcvars)) {
        Write-Log "2. installing Visual Studio 2022 Build Tools (C++ workload)"
        $p = Start-Process -FilePath (Join-Path $root 'vs\vs_BuildTools.exe') -Wait -PassThru -ArgumentList @(
            '--quiet', '--wait', '--norestart', '--nocache', '--add', 'Microsoft.VisualStudio.Workload.VCTools', '--includeRecommended')
        if ($p.ExitCode -notin 0, 3010) { throw "Build Tools installer exit code $($p.ExitCode)" }
        if (-not (Test-Path $vcvars)) { throw "vcvars64.bat not found after the Build Tools install" }
    } else { Write-Log "2. Build Tools already present" }

    # 3. pgvector v0.8.7 (pgvector's own Windows steps).
    if (-not (Test-Path (Join-Path $pgHome 'share\extension\vector.control'))) {
        Write-Log "3. building pgvector v0.8.7"
        $cmd = "call `"$vcvars`" && set `"PGROOT=$pgHome`" && cd /d `"$root\pgvector`" && nmake /nologo /F Makefile.win && nmake /nologo /F Makefile.win install"
        cmd.exe /c $cmd 2>&1 | Out-File -FilePath (Join-Path $root 'pgvector_build.log') -Encoding utf8
        if ($LASTEXITCODE -ne 0) { throw "pgvector build failed (see pgvector_build.log)" }
    } else { Write-Log "3. pgvector already installed" }

    $ErrorActionPreference = 'Continue'          # from here psql writes NOTICEs to stderr; each step checks its exit code
    # 4. Server settings: local connections only, WAL archive every 5 minutes, slow statements logged.
    Write-Log "4. configuring the server"
    $acct = (Get-CimInstance Win32_Service -Filter "Name='$service'").StartName
    New-Item -ItemType Directory -Force $walDir | Out-Null
    icacls $walDir /grant "${acct}:(OI)(CI)M" | Out-Null
    $env:PGPASSWORD = $su
    $settings = @"
ALTER SYSTEM SET listen_addresses = 'localhost';
ALTER SYSTEM SET password_encryption = 'scram-sha-256';
ALTER SYSTEM SET archive_mode = 'on';
ALTER SYSTEM SET archive_command = 'copy "%p" "D:\PostgreSQL\18\wal_archive\%f"';
ALTER SYSTEM SET archive_timeout = '300s';
ALTER SYSTEM SET log_min_duration_statement = '500ms';
ALTER SYSTEM SET log_connections = 'on';
ALTER SYSTEM SET log_lock_waits = 'on';
"@
    $settings | & $psql -X -q -v ON_ERROR_STOP=1 -h localhost -U postgres -d postgres -f - 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "ALTER SYSTEM failed" }
    Restart-Service -Name $service -ErrorAction Stop
    Start-Sleep -Seconds 5

    # 5. Application login, database and extensions.
    Write-Log "5. creating role apis_app, database apis, extensions"
    $sql = @"
SELECT 'CREATE ROLE apis_app LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'apis_app') \gexec
ALTER ROLE apis_app WITH LOGIN PASSWORD :'pw';
SELECT 'CREATE DATABASE apis OWNER apis_app ENCODING ''UTF8'' TEMPLATE template0' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'apis') \gexec
\c apis
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
"@
    $sql | & $psql -X -q -v ON_ERROR_STOP=1 -v "pw=$app" -h localhost -U postgres -d postgres -f - 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "role / database / extension step failed" }
    # Read-only role for APISIQ queries (migration 0033 grants it table rights); apis_app may SET ROLE to it.
    "SELECT 'CREATE ROLE apis_readonly NOLOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'apis_readonly') \gexec`nGRANT apis_readonly TO apis_app;" |
        & $psql -X -q -v ON_ERROR_STOP=1 -h localhost -U postgres -d apis -f - 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "apis_readonly role step failed" }
    # pgvector is optional: Windows Application Control may refuse the locally built vector.dll; search then uses full text.
    $v = 'CREATE EXTENSION IF NOT EXISTS vector;' | & $psql -X -q -v ON_ERROR_STOP=1 -h localhost -U postgres -d apis -f - 2>&1
    $vok = $LASTEXITCODE -eq 0
    if (-not $vok) { Write-Log "5b. vector extension NOT enabled: $(($v | Select-Object -First 1) -replace '^.*ERROR:\s*', '')" } else { Write-Log "5b. vector extension enabled" }

    # 6. Connection settings for the server .env at cutover (stays in the secrets folder).
    Set-Content -Path (Join-Path $secrets 'apis_app.env') -Encoding ascii -Value @(
        'DB_HOST=localhost', 'DB_PORT=5432', 'DB_NAME=apis', 'DB_USER=apis_app', "DB_PASSWORD=$app", "PG_BIN_DIR=$pgHome\bin")

    # 7. Report (no secrets).
    $q = "SELECT version(); SHOW listen_addresses; SHOW archive_mode; SHOW archive_timeout; SELECT extname || ' ' || extversion FROM pg_extension ORDER BY 1;"
    $out = & $psql -X -A -t -h localhost -U postgres -d apis -c $q 2>&1
    $out | ForEach-Object { Write-Log "   $_" }
    Write-Log "=== install OK"
} catch {
    Write-Log "=== install FAILED: $($_.Exception.Message)"
    exit 1
} finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
