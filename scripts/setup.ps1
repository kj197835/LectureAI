# Windows 개발 환경 설정:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
#
# 가상환경(.venv)을 만들지 않고 PC에 설치된 Python(3.11 이상, 권장 3.14)에 바로 설치한다.
# 설치 뒤에는 어느 창에서든 `python -m lecture_manager` 로 실행할 수 있다.
# 다른 파이썬을 쓰려면:  $env:PYTHON = "C:\경로\python.exe"; powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Test-BasePython([string]$exe) {
    # 3.11 이상이고 가상환경 안의 python 이 아닌 것만 (PC 설치본)
    if (-not $exe -or -not (Test-Path $exe)) { return $false }
    & $exe -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) and sys.prefix == sys.base_prefix else 1)" 2>$null
    return $LASTEXITCODE -eq 0
}

function Find-Python {
    if ($env:PYTHON -and (Test-BasePython $env:PYTHON)) { return $env:PYTHON }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in "3.14", "3.13", "3.12", "3.11") {
            $exe = (& py "-$v" -c "import sys; print(sys.executable)" 2>$null)
            if ($LASTEXITCODE -eq 0 -and (Test-BasePython $exe)) { return $exe }
        }
    }
    foreach ($exe in (Get-Command python -All -ErrorAction SilentlyContinue).Source) {
        if ($exe -notlike "*WindowsApps*" -and (Test-BasePython $exe)) { return $exe }  # Microsoft Store 바로가기 제외
    }
    return $null
}

$py = Find-Python
if (-not $py) {
    Write-Host "Python 3.11 이상이 없어 Python 3.14 를 설치합니다 (사용자 계정용, 관리자 권한 불필요)…"
    winget install --id Python.Python.3.14 -e --scope user --accept-package-agreements --accept-source-agreements `
        --override "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=0 Include_test=0"
    $py = "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe"
    if (-not (Test-BasePython $py)) { throw "Python 설치를 확인하지 못했습니다. https://www.python.org/downloads/ 에서 설치한 뒤 다시 실행하세요." }
}
Write-Host "Python: $py ($(& $py -c 'import platform; print(platform.python_version())'))"

& $py -m pip install --no-warn-script-location --upgrade pip
& $py -m pip install --no-warn-script-location -e ".[all,dev,build]"
if ($LASTEXITCODE -ne 0) { throw "패키지 설치에 실패했습니다." }

# `python`, `pip`, `pytest` 를 바로 쓸 수 있게 사용자 PATH 맨 앞에 등록 (이미 있으면 그대로)
$dirs = @((Split-Path $py), (Join-Path (Split-Path $py) "Scripts"))
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$parts = @($userPath -split ";" | Where-Object { $_ })
$missing = @($dirs | Where-Object { $parts -notcontains $_ })
if ($missing.Count) {
    [Environment]::SetEnvironmentVariable("Path", (($dirs + ($parts | Where-Object { $dirs -notcontains $_ })) -join ";"), "User")
    Write-Host "PATH 에 추가: $($missing -join ', ')  (새로 연 터미널부터 적용)"
}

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

if (Test-Path .venv) {
    Write-Host ""
    Write-Host "이전 가상환경 .venv 는 더 이상 쓰지 않습니다. 지워도 됩니다:  Remove-Item -Recurse -Force .venv"
}
Write-Host ""
Write-Host "테스트:  python -m pytest -q"
Write-Host "실행:    python -m lecture_manager"
Write-Host "exe:     python scripts\build_exe.py"
