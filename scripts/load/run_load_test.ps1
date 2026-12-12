# Ramp 10 -> 50 -> 100 virtual users against the LOCAL stack and save CSV reports.
# Usage: powershell -ExecutionPolicy Bypass -File scripts\load\run_load_test.ps1 -Label baseline
# Note: orders go through your development SQS queues.
param(
    [string]$Label = "run",
    [int]$Minutes = 2,
    [int[]]$Users = @(10, 50, 100)
)
$ErrorActionPreference = "Continue"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$out = Join-Path $repo "load-results\$Label"
New-Item -ItemType Directory -Force $out | Out-Null
$env:COMPOSE_BAKE = "false"

Push-Location $repo
try {
    # Every virtual user shares one IP, so the per-IP limits must be raised for the test only.
    $env:API_RATE = "5000r/s"
    $env:LOGIN_RATE = "500r/s"
    docker compose up -d --wait gateway | Out-Null

    foreach ($n in $Users) {
        Write-Host "=== $Label : $n users for $Minutes min ==="
        docker run --rm -v "${PSScriptRoot}:/load" -v "${out}:/out" locustio/locust `
            -f /load/locustfile.py --headless -u $n -r 10 -t "${Minutes}m" `
            -H http://host.docker.internal:8080 --csv "/out/u$n" --only-summary --exit-code-on-error 0
    }
}
finally {
    # Put the normal rate limits back, even if the test failed.
    Remove-Item Env:API_RATE, Env:LOGIN_RATE -ErrorAction SilentlyContinue
    docker compose up -d --wait gateway | Out-Null
    Pop-Location
}
