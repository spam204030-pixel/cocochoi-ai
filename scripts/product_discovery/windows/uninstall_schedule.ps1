# COCOCHOI 상품 발굴 — 예약 작업 해제 (데이터·보고서·기록은 지우지 않음)
# 실행: powershell -ExecutionPolicy Bypass -File scripts\product_discovery\windows\uninstall_schedule.ps1
$ErrorActionPreference = 'Stop'
$TaskName = 'COCOCHOI 상품발굴 자동실행'
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $task) { Write-Host '등록된 예약 작업이 없습니다.'; exit 0 }
$ans = Read-Host '예약 작업을 해제할까요? 데이터·보고서·실행 기록은 그대로 남습니다. (Y/N)'
if ($ans -notmatch '^[Yy]$') { Write-Host '해제하지 않았습니다.'; exit 0 }
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
Write-Host '[완료] 예약 작업을 해제했습니다. 다시 쓰려면 install_schedule.ps1 을 실행하세요.' -ForegroundColor Green
