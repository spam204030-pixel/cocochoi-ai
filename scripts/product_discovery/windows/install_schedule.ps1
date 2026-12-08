# COCOCHOI 상품 발굴 — 예약 작업 등록
# 대표가 직접 실행합니다. 관리자 권한은 필요 없습니다 (현재 사용자 작업으로 등록).
# 실행: powershell -ExecutionPolicy Bypass -File scripts\product_discovery\windows\install_schedule.ps1
$ErrorActionPreference = 'Stop'
$TaskName = 'COCOCHOI 상품발굴 자동실행'
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    Write-Host '[오류] uv 를 찾을 수 없습니다. 터미널에서 uv --version 이 되는지 확인해 주세요.' -ForegroundColor Red
    exit 1
}
$uvPath = $uv.Source
if (-not (Test-Path (Join-Path $Repo '.env'))) {
    Write-Host '[주의] .env 파일이 없습니다. 키가 없으면 예약 실행이 실패로 기록됩니다.' -ForegroundColor Yellow
}
$user = "$env:USERDOMAIN\$env:USERNAME"

Write-Host ''
Write-Host '=== 등록할 예약 작업 ==='
Write-Host "이름      : $TaskName"
Write-Host "폴더      : $Repo"
Write-Host '실행 시각 : 매일 08:00 (월요일은 주간 상품 발굴 -> 검색 추이 -> 일일 점검 순서)'
Write-Host '보완 실행 : PC가 꺼져 있었거나 절전이었으면 켜진 뒤 실행, 로그온 5분 뒤에도 한 번 확인'
Write-Host '중복 방지 : 같은 날 이미 성공한 작업은 다시 하지 않음, 동시에 두 번 실행 안 함'
Write-Host "사용자    : $user (일반 권한)"
Write-Host ''
$ans = Read-Host '이대로 등록할까요? (Y/N)'
if ($ans -notmatch '^[Yy]$') { Write-Host '등록하지 않았습니다.'; exit 0 }

$cmd = "& '$uvPath' run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/scheduler.py auto"
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"$cmd`"" -WorkingDirectory $Repo
$daily = New-ScheduledTaskTrigger -Daily -At '08:00'
$logon = New-ScheduledTaskTrigger -AtLogOn -User $user
$logon.Delay = 'PT5M'
# 놓친 실행은 켜진 뒤 실행(StartWhenAvailable), 동시 실행 금지(IgnoreNew), 실패 시 자동 반복 없음(재시작 설정 없음), 1시간 제한
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$desc = 'COCOCHOI 상품 발굴: 매일 일일 점검, 월요일 주간 작업. 자동 사입/상품 등록 없음.'
try {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($daily, $logon) -Settings $settings `
        -Principal $principal -Description $desc -Force | Out-Null
    $mode = '매일 08:00 + 로그온 5분 뒤 확인'
} catch {
    Write-Host "[알림] 로그온 확인은 이 PC 권한으로 등록되지 않아 매일 08:00 만 등록합니다. ($($_.Exception.Message))" -ForegroundColor Yellow
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $daily -Settings $settings `
        -Principal $principal -Description $desc -Force | Out-Null
    $mode = '매일 08:00 (놓친 실행은 PC를 켜면 보완)'
}
$info = Get-ScheduledTask -TaskName $TaskName | Get-ScheduledTaskInfo
Write-Host ''
Write-Host "[완료] 예약 작업 등록됨 — $mode" -ForegroundColor Green
Write-Host "다음 실행: $($info.NextRunTime)"
Write-Host '상태 확인: powershell -ExecutionPolicy Bypass -File scripts\product_discovery\windows\schedule_status.ps1'
