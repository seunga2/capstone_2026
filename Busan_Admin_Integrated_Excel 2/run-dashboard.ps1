param([string]$Python = $env:DASHBOARD_PYTHON)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONUTF8 = '1'
$dashboardCandidates = if ($Python) {
    @($Python)
} elseif ($env:CCTV_DASHBOARD_PYTHON) {
    @($env:CCTV_DASHBOARD_PYTHON)
} else {
    @((Join-Path $PSScriptRoot '.venv-cctv/Scripts/python.exe'),
      (Join-Path $PSScriptRoot '.venv/Scripts/python.exe'),
      (Join-Path $PSScriptRoot 'rr313/Scripts/python.exe'),
      (Join-Path $env:USERPROFILE 'venvs/rr313/Scripts/python.exe'),
      'python')
}
$dashboardPython = $null
foreach ($candidatePython in $dashboardCandidates) {
    $candidateExecutable = if (Test-Path -LiteralPath $candidatePython -PathType Leaf) {
        (Resolve-Path -LiteralPath $candidatePython).Path
    } else {
        (Get-Command -Name $candidatePython -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    }
    if (-not $candidateExecutable) { continue }
    try {
        & $candidateExecutable -B -c 'import streamlit' *> $null
        if ($LASTEXITCODE -eq 0) { $dashboardPython = $candidateExecutable; break }
    } catch { continue }
}
if (-not $dashboardPython) {
    throw 'Set CCTV_DASHBOARD_PYTHON to an existing Python environment with requirements-dashboard.txt installed.'
}
& $dashboardPython start_all.py
exit $LASTEXITCODE
