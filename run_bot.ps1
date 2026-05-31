param(
    [string]$Python = "python",
    [switch]$DryRun,
    [switch]$DetectChatId
)

if (-not $env:TELEGRAM_TOKEN) {
    Write-Error "Falta la variable de entorno TELEGRAM_TOKEN"
    exit 1
}

$args = @("bot_precios.py")
if ($DryRun) {
    $args += "--dry-run"
}
if ($DetectChatId) {
    $args += "--detect-chat-id"
}

& $Python @args
exit $LASTEXITCODE
