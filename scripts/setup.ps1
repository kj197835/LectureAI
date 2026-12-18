# Windows 개발 환경 설정:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { & py -3 -m venv .venv } else { & python -m venv .venv }
& .venv\Scripts\python.exe -m pip install --upgrade pip
& .venv\Scripts\python.exe -m pip install -e ".[all,dev]"

Write-Host ""
Write-Host "== 선택 도구 확인 =="
foreach ($tool in "ffmpeg", "ffprobe") {
    if (Get-Command $tool -ErrorAction SilentlyContinue) { Write-Host "[OK] $tool" }
    else { Write-Host "[--] $tool 없음 (권장: winget install Gyan.FFmpeg)" }
}
if (Test-Path "$env:ProgramFiles\Google\Chrome\Application\chrome.exe") { Write-Host "[OK] Chrome" }
else { Write-Host "[--] Chrome 없음 (녹화 기능에 필요: winget install Google.Chrome)" }
if (Test-Path "$env:ProgramFiles\obs-studio") { Write-Host "[OK] OBS Studio" }
else { Write-Host "[--] OBS Studio 없음 (녹화 기능에만 필요: winget install OBSProject.OBSStudio)" }

Write-Host ""
Write-Host "테스트:  .venv\Scripts\python -m pytest -q"
Write-Host "실행:    .venv\Scripts\python -m lecture_manager"
