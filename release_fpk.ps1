[CmdletBinding()]
param(
    [ValidateSet("", "patch", "minor", "major")]
    [string]$Bump = "",
    [string]$Version = "",
    [switch]$DryRun,
    [switch]$BumpOnly,
    [switch]$Yes,
    [switch]$ForceSync,
    [switch]$AllowNonIncreasing,
    [switch]$NoRollback
)
$ErrorActionPreference = "Stop"
$Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) {
    $Python = (Get-Command python -ErrorAction Stop).Source
}
$Arguments = @((Join-Path $PSScriptRoot "scripts\release_fpk.py"))
if ($Bump) { $Arguments += @("--bump", $Bump.ToLowerInvariant()) }
if ($Version) { $Arguments += @("--version", $Version) }
if ($DryRun) { $Arguments += "--dry-run" }
if ($BumpOnly) { $Arguments += "--bump-only" }
if ($Yes) { $Arguments += "--yes" }
if ($ForceSync) { $Arguments += "--force-sync" }
if ($AllowNonIncreasing) { $Arguments += "--allow-non-increasing" }
if ($NoRollback) { $Arguments += "--no-rollback" }
& $Python @Arguments
exit $LASTEXITCODE
