# COCOCHOI 상품 발굴 — 예약 상태 확인 (아무것도 바꾸지 않음)
# 실행: powershell -ExecutionPolicy Bypass -File scripts\product_discovery\windows\schedule_status.ps1
$TaskName = 'COCOCHOI 상품발굴 자동실행'
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $task) {
    Write-Host '예약 작업: 등록 안 됨 (install_schedule.ps1 로 등록)' -ForegroundColor Yellow
} else {
    $info = $task | Get-ScheduledTaskInfo
    $result = if ($info.LastTaskResult -eq 0) { '성공(0)' } elseif ($info.LastTaskResult -eq 267011) { '아직 실행 안 함' } else { "확인 필요($($info.LastTaskResult))" }
    Write-Host "예약 작업 : 등록됨 ($($task.State))"
    Write-Host "마지막 실행: $($info.LastRunTime) · 결과 $result"
    Write-Host "다음 실행 : $($info.NextRunTime)"
    Write-Host ('실행 조건 : ' + (($task.Triggers | ForEach-Object { $_.CimClass.CimClassName -replace 'MSFT_Task|Trigger','' }) -join ', '))
}
Write-Host ''
$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($uv) {
    Push-Location $Repo
    & $uv.Source run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/scheduler.py 상태
    Pop-Location
} else {
    Write-Host '[주의] uv 를 찾을 수 없어 실행 기록은 표시하지 못했습니다.' -ForegroundColor Yellow
}
