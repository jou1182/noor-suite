# Noor suite launcher (spec 002, T042). Does not replace launcher\noor-demo.ps1 (spec 001).
# Starts the home on 127.0.0.1:5310 and every received web platform on its plan.md port,
# with the network guard on. All refusal checks live in packages\noor_runtime\noor_runtime\launcher.py
# (missing variables are named, identity must build, cloud provider mode is refused).
#
# Usage (from the repository root, after setting the variables in your own session):
#   powershell -ExecutionPolicy Bypass -File launcher\noor-suite.ps1 -Check   # checks + plan only
#   powershell -ExecutionPolicy Bypass -File launcher\noor-suite.ps1          # start

param([switch]$Check)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    [Console]::Error.WriteLine("Python virtual environment not found (.venv). See README.md (development section).")
    exit 2
}

$guard = Join-Path $repo 'tests\support\no_network'
$env:NOOR_NETGUARD = '1'
$env:PYTHONPATH = (@($guard, (Join-Path $repo 'platforms\nmis'), (Join-Path $repo 'packages\noor_identity'),
    (Join-Path $repo 'packages\noor_sso\python'), (Join-Path $repo 'packages\noor_runtime')) -join [IO.Path]::PathSeparator)
$guardJs = (Join-Path $guard 'no_network.cjs').Replace('\', '/')
$env:NODE_OPTIONS = "--require `"$guardJs`""

$launchArgs = @('-m', 'noor_runtime.launcher', '--repo', $repo)
if ($Check) { $launchArgs += '--check' }
& $python @launchArgs
exit $LASTEXITCODE
