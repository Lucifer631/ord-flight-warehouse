param(
    [string]$Python = 'python',
    [switch]$Download,
    [string]$DataRoot
)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONTZPATH = ''
$env:PYTHONDONTWRITEBYTECODE = '1'

function Invoke-TrialPython {
    $scriptPath=Join-Path $PSScriptRoot $args[0]
    $stepArguments=@($args | Select-Object -Skip 1)
    & $Python $scriptPath @stepArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Python step failed ($LASTEXITCODE): $($args[0])"
    }
}

function Get-InputFile([string]$Url, [string]$Path) {
    if (Test-Path -LiteralPath $Path) { return }
    if (!$Download) { throw "Missing $Path. Supply the original file or run with -Download." }
    $proxyArgs = @()
    $internet = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction SilentlyContinue
    $proxy = [string]$internet.ProxyServer
    if ($proxy -match '(?:^|;)https=([^;]+)') { $proxy = $Matches[1] }
    elseif ($proxy -match '(?:^|;)http=([^;]+)') { $proxy = $Matches[1] }
    if ($internet.ProxyEnable -eq 1 -and $proxy -match '^(?:http://)?(?:127\.0\.0\.1|localhost):[0-9]+$') {
        $proxyArgs = @('--proxy', $proxy)
    }
    & curl.exe @proxyArgs --fail --location --silent --show-error --connect-timeout 15 --max-time 300 --continue-at - --output "$Path.part" $Url
    if ($LASTEXITCODE -ne 0) { throw "Download incomplete for $Path. Run again to resume." }
    Move-Item -LiteralPath "$Path.part" -Destination $Path
}

if (-not $DataRoot) {
    $projectRoot=Split-Path -Parent $PSScriptRoot
    $configuration=Get-Content -LiteralPath (Join-Path $projectRoot 'config.local.json') -Raw | ConvertFrom-Json
    $DataRoot=$configuration.ontime_source
    if (-not [IO.Path]::IsPathRooted($DataRoot)) {$DataRoot=Join-Path $projectRoot $DataRoot}
}
New-Item -ItemType Directory -Force -Path $DataRoot | Out-Null
Push-Location -LiteralPath $DataRoot
try {
    New-Item -ItemType Directory -Force -Path 'data/raw' | Out-Null
    $months = @('2025-02', '2025-03', '2025-04')
    $profiles = @()
    foreach ($month in $months) {
        $number = [int]($month.Split('-')[1])
        $zip = "data/raw/bts_$month.zip"
        $profile = "data/checks/bts_$month.json"
        Get-InputFile "https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_2025_$number.zip" $zip
        Invoke-TrialPython profile_bts.py $zip --month $month --output $profile
        $profiles += $profile
    }
    $airports = 'data/raw/ourairports_airports.csv'
    $reference = 'data/raw/openflights_airports.dat'
    Get-InputFile 'https://ourairports.com/data/airports.csv' $airports
    Get-InputFile 'https://raw.githubusercontent.com/jpatokal/openflights/master/data/airports.dat' $reference
    $mapping = 'data/checks/airport_timezones.json'
    Invoke-TrialPython airport_timezones.py --profiles @profiles --ourairports $airports --openflights $reference --output $mapping
    $legs = @()
    foreach ($month in $months) {
        $legFile = "data/staging/legs_$month.parquet"
        Invoke-TrialPython normalize_utc.py --archive "data/raw/bts_$month.zip" --month $month --mapping $mapping --output $legFile --report "data/checks/utc_$month.json"
        $legs += $legFile
    }
    Invoke-TrialPython pair_flights.py --legs @legs --month 2025-03 --hub ORD --output 'data/staging/pairs_2025-03.parquet' --report 'data/checks/pairs_2025-03.json'
}
finally {
    Pop-Location
}
