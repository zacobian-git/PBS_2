# Builds dist\PrakashSetup.exe. Needs Python with requirements.txt and pyinstaller, and Inno Setup 6.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$version = python -c "import runpy; print(runpy.run_path('app/version.py')['VERSION'])"
python -m PyInstaller --clean --noconfirm --log-level WARN installer/app.spec
if ($LASTEXITCODE) { throw 'PyInstaller failed' }
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { throw 'Install Inno Setup 6 first' }
& $iscc /Q "/DAppVersion=$version" installer\setup.iss
if ($LASTEXITCODE) { throw 'Inno Setup failed' }
Get-Item dist\PrakashSetup.exe
