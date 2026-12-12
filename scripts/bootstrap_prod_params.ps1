<#
.SYNOPSIS
    Bootstraps ShopSphere production configuration and secrets in AWS SSM Parameter Store (/shopsphere/prod/*).
.DESCRIPTION
    Works in Windows PowerShell 5.1 and PowerShell 7.
    Reads S3 bucket and production SQS queue URLs from `terraform output -json` in infra/terraform.
    Generates cryptographic random values for missing SecureStrings without printing or saving them.
    Never overwrites existing parameters (safe to run multiple times).
#>

$ErrorActionPreference = "Continue"
$Region = "ap-south-1"
$Prefix = "/shopsphere/prod"

# 1. Verify required tools and AWS session credentials
if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    Write-Error "AWS CLI ('aws') is not installed or not in PATH."
    exit 1
}

if (-not (Get-Command terraform -ErrorAction SilentlyContinue)) {
    Write-Error "Terraform ('terraform') is not installed or not in PATH."
    exit 1
}

if ([string]::IsNullOrWhiteSpace($env:AWS_ACCESS_KEY_ID) -or [string]::IsNullOrWhiteSpace($env:AWS_SECRET_ACCESS_KEY)) {
    Write-Error "AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY must be set in your terminal session."
    exit 1
}

# 2. Read S3_BUCKET and production SQS queue URLs from Terraform outputs
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$TfDir = Join-Path $RepoRoot "infra\terraform"

if (-not (Test-Path $TfDir)) {
    Write-Error "Terraform directory not found: $TfDir"
    exit 1
}

Push-Location $TfDir
try {
    $TfJsonRaw = terraform output -json 2>&1
    $TfExit = $LASTEXITCODE
}
finally {
    Pop-Location
}

if ($TfExit -ne 0) {
    Write-Error "Failed to read 'terraform output -json' from $TfDir. Run 'terraform apply' first.`n$TfJsonRaw"
    exit 1
}

try {
    $TfOut = ($TfJsonRaw | Out-String) | ConvertFrom-Json
}
catch {
    Write-Error "Could not parse JSON from 'terraform output -json': $_"
    exit 1
}

$S3Bucket = $TfOut.s3_bucket_name.value
$SqsOrderCreatedUrl = $TfOut.sqs_main_queue_urls.value."order-created"
$SqsPaymentResultUrl = $TfOut.sqs_main_queue_urls.value."payment-result"
$SqsNotificationsUrl = $TfOut.sqs_main_queue_urls.value.notifications

if (
    [string]::IsNullOrWhiteSpace($S3Bucket) -or
    [string]::IsNullOrWhiteSpace($SqsOrderCreatedUrl) -or
    [string]::IsNullOrWhiteSpace($SqsPaymentResultUrl) -or
    [string]::IsNullOrWhiteSpace($SqsNotificationsUrl)
) {
    Write-Error "Missing expected outputs (s3_bucket_name or sqs_main_queue_urls) from Terraform."
    exit 1
}

# 3. Cryptographic random string generator (letters + digits only)
function New-RandomAlphanumeric {
    param(
        [Parameter(Mandatory = $true)]
        [int]$Length
    )

    $Chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    $Rng = New-Object System.Security.Cryptography.RNGCryptoServiceProvider
    $Result = New-Object System.Text.StringBuilder
    $ByteBuf = New-Object byte[] 1

    try {
        while ($Result.Length -lt $Length) {
            $Rng.GetBytes($ByteBuf)
            $Val = $ByteBuf[0]
            # 248 is the largest multiple of 62 <= 256 so character selection has zero bias.
            if ($Val -lt 248) {
                [void]$Result.Append($Chars[$Val % 62])
            }
        }
        return $Result.ToString()
    }
    finally {
        $Rng.Dispose()
    }
}

# 4. Create parameter only if it does not already exist (never overwrite)
function Ensure-SsmParameter {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ShortName,
        [Parameter(Mandatory = $true)]
        [ValidateSet("String", "SecureString")]
        [string]$Type,
        [Parameter(Mandatory = $false)]
        [string]$Value = "",
        [Parameter(Mandatory = $false)]
        [int]$RandomLength = 0,
        [Parameter(Mandatory = $false)]
        [switch]$PromptSecure
    )

    $FullName = "$Prefix/$ShortName"

    $CheckOut = aws ssm get-parameter `
        --name $FullName `
        --region $Region `
        --query "Parameter.Name" `
        --output text 2>&1
    $CheckExit = $LASTEXITCODE

    if ($CheckExit -eq 0) {
        Write-Host "${FullName}: exists, kept"
        return
    }

    $CheckText = ($CheckOut | Out-String)
    if ($CheckText -notmatch "ParameterNotFound") {
        Write-Error "Error checking parameter ${FullName}: $CheckText"
        exit 1
    }

    if ($PromptSecure) {
        $SecureInput = Read-Host "Enter $ShortName" -AsSecureString
        $Bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureInput)
        try {
            $ActualValue = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($Bstr)
        }
        finally {
            [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Bstr)
        }
        if ([string]::IsNullOrWhiteSpace($ActualValue)) {
            Write-Error "$ShortName cannot be empty."
            exit 1
        }
    }
    elseif ($RandomLength -gt 0) {
        $ActualValue = New-RandomAlphanumeric -Length $RandomLength
    }
    else {
        $ActualValue = $Value
    }

    $PutOut = aws ssm put-parameter `
        --name $FullName `
        --type $Type `
        --value $ActualValue `
        --region $Region `
        --output json 2>&1
    $PutExit = $LASTEXITCODE

    # Clear secret variable reference immediately
    $ActualValue = $null

    if ($PutExit -ne 0) {
        Write-Error "Failed to create parameter ${FullName}: $($PutOut | Out-String)"
        exit 1
    }

    Write-Host "${FullName}: created ($Type)"
}

# 5. SecureString parameters (generated randomly; never printed or written to disk)
Ensure-SsmParameter -ShortName "DB_ROOT_PASSWORD" -Type "SecureString" -RandomLength 32
Ensure-SsmParameter -ShortName "DB_PASSWORD"      -Type "SecureString" -RandomLength 32
Ensure-SsmParameter -ShortName "JWT_SECRET"       -Type "SecureString" -RandomLength 64
Ensure-SsmParameter -ShortName "INTERNAL_API_KEY" -Type "SecureString" -RandomLength 32
Ensure-SsmParameter -ShortName "LLM_API_KEY"      -Type "SecureString" -PromptSecure

# 6. Plain String parameters
Ensure-SsmParameter -ShortName "DB_USER"                 -Type "String" -Value "shop"
Ensure-SsmParameter -ShortName "JWT_EXPIRE_MINUTES"      -Type "String" -Value "60"
Ensure-SsmParameter -ShortName "PAYMENT_MAX_AMOUNT"      -Type "String" -Value "1000"
Ensure-SsmParameter -ShortName "PAYMENT_FLAKY_RATE"      -Type "String" -Value "0"
Ensure-SsmParameter -ShortName "AWS_REGION"              -Type "String" -Value $Region
Ensure-SsmParameter -ShortName "S3_BUCKET"               -Type "String" -Value $S3Bucket
Ensure-SsmParameter -ShortName "SQS_ORDER_CREATED_URL"   -Type "String" -Value $SqsOrderCreatedUrl
Ensure-SsmParameter -ShortName "SQS_PAYMENT_RESULT_URL"  -Type "String" -Value $SqsPaymentResultUrl
Ensure-SsmParameter -ShortName "SQS_NOTIFICATIONS_URL"   -Type "String" -Value $SqsNotificationsUrl
Ensure-SsmParameter -ShortName "LLM_PROVIDER"            -Type "String" -Value "gemini"
Ensure-SsmParameter -ShortName "LLM_MODEL"               -Type "String" -Value "gemini-2.5-flash"
Ensure-SsmParameter -ShortName "AI_DAILY_BUDGET"         -Type "String" -Value "100"
Ensure-SsmParameter -ShortName "AI_USER_PER_MINUTE"      -Type "String" -Value "5"

# 7. List only parameter NAMES and TYPES at the end (never values)
Write-Host "`n=== Parameters in $Prefix ($Region) ===" -ForegroundColor Green
$ListJson = aws ssm get-parameters-by-path `
    --path $Prefix `
    --region $Region `
    --query "Parameters[].{Name:Name,Type:Type}" `
    --output json 2>&1

if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to list parameters in ${Prefix}: $($ListJson | Out-String)"
    exit 1
}

(($ListJson | Out-String) | ConvertFrom-Json) | Sort-Object Name | Format-Table Name, Type -AutoSize
