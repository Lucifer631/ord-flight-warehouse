param(
 [ValidateSet('doctor','migrate','refresh','benchmark','configure-powerbi','test','review','review-replay')]
 [string]$Task='doctor',
 [string[]]$Month=@('2025-03'),
 [ValidateSet('before','after')][string]$Label='after'
)
$ErrorActionPreference='Stop'
$env:PYTHONUTF8='1'
$pythonPath=Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {throw 'Create the .venv environment and install requirements.txt first.'}
$entry=@{
 'doctor'='scripts/doctor.py'; 'migrate'='scripts/migrate.py';
 'refresh'='scripts/refresh_month.py'; 'benchmark'='scripts/benchmark.py';
 'configure-powerbi'='scripts/configure_powerbi.py'; 'test'='tests/verify_month_refresh.py';
 'review'='scripts/review_workbench.py'; 'review-replay'='scripts/review_publication.py'
}[$Task]
$taskArguments=@((Join-Path $PSScriptRoot $entry))
if($Task -eq 'refresh'){$taskArguments+='--month';$taskArguments+=$Month}
if($Task -eq 'benchmark'){$taskArguments+=$Label}
& $pythonPath @taskArguments
if($LASTEXITCODE -ne 0){throw "Task failed: $Task"}
