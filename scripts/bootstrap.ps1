param()

$ErrorActionPreference = "Stop"
$Root = Resolve-Path "$PSScriptRoot\.."
Push-Location $Root
try {
  python -m venv .venv
  & ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
  & ".\.venv\Scripts\python.exe" -m pip install -c requirements.lock -e .[dev]
  & ".\.venv\Scripts\python.exe" -m pip check
}
finally {
  Pop-Location
}

