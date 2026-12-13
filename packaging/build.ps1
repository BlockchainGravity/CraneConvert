<#
Builds dist\CraneConvert (PyInstaller) and packaging\Output\CraneConvert-Setup-<version>.exe (Inno Setup).

Needs: the project venv (.venv with requirements + pyinstaller), Inno Setup 6.
Downloads (once, cached in packaging\vendor, SHA-256 verified):
  ffmpeg  - gyan.dev "release essentials" build (GPLv3, includes NVENC)
  deno    - JavaScript runtime yt-dlp uses for YouTube
#>
param([string]$Version = "")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$py = Join-Path $root ".venv\Scripts\python.exe"
$vendor = Join-Path $PSScriptRoot "vendor"
$build = Join-Path $PSScriptRoot "build"
New-Item -ItemType Directory -Force $vendor, $build | Out-Null
if (-not $Version) { $Version = (& $py -c "import sys; sys.path.insert(0, r'$root'); import craneconvert; print(craneconvert.__version__)").Trim() }
Write-Host "Building CraneConvert $Version"

function Get-Verified([string]$url, [string]$shaUrl, [string]$dest) {
    if (Test-Path $dest) { return }
    Write-Host "Downloading $url"
    Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing
    $c = (Invoke-WebRequest -Uri $shaUrl -UseBasicParsing).Content
    if ($c -is [byte[]]) { $c = [System.Text.Encoding]::UTF8.GetString($c) }
    # checksum files come as "hash  file" or PowerShell's "Hash : HASH" list format
    $m = [regex]::Match($c, '\b[0-9a-fA-F]{64}\b')
    if (-not $m.Success) { Remove-Item $dest; throw "No SHA-256 found in $shaUrl" }
    $expected = $m.Value.ToLower()
    $actual = (Get-FileHash $dest -Algorithm SHA256).Hash.ToLower()
    if ($expected -ne $actual) { Remove-Item $dest; throw "SHA-256 mismatch for $url" }
}

# ---- ffmpeg ------------------------------------------------------------------
$ffZip = Join-Path $vendor "ffmpeg-release-essentials.zip"
Get-Verified "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" `
             "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256" $ffZip
$ffDir = Join-Path $vendor "ffmpeg"
if (-not (Test-Path "$ffDir\ffmpeg.exe")) {
    $tmp = Join-Path $vendor "ffmpeg-unpack"
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    Expand-Archive $ffZip $tmp
    $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
    New-Item -ItemType Directory -Force $ffDir | Out-Null
    Copy-Item "$($inner.FullName)\bin\ffmpeg.exe" $ffDir
    Copy-Item "$($inner.FullName)\LICENSE" "$ffDir\FFMPEG-LICENSE.txt"
    Copy-Item "$($inner.FullName)\README.txt" "$ffDir\FFMPEG-README.txt" -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force $tmp
}

# ---- deno --------------------------------------------------------------------
$denoZip = Join-Path $vendor "deno-x86_64-pc-windows-msvc.zip"
Get-Verified "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip" `
             "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip.sha256sum" $denoZip
$denoDir = Join-Path $vendor "deno"
if (-not (Test-Path "$denoDir\deno.exe")) { Expand-Archive $denoZip $denoDir }

# ---- PyInstaller -------------------------------------------------------------
(& $py -c "import yt_dlp.version as v; print(v.__version__)").Trim() | Set-Content -Encoding ascii "$build\bundled_ytdlp.txt"
& $py -m PyInstaller --noconfirm --clean --log-level WARN `
    --distpath (Join-Path $root "dist") --workpath (Join-Path $build "pyi") (Join-Path $PSScriptRoot "craneconvert.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$dist = Join-Path $root "dist\CraneConvert"
New-Item -ItemType Directory -Force "$dist\bin" | Out-Null
Copy-Item "$ffDir\*" "$dist\bin\" -Force
Copy-Item "$denoDir\deno.exe" "$dist\bin\" -Force
Copy-Item (Join-Path $root "LICENSE"), (Join-Path $root "THIRD_PARTY_NOTICES.md") $dist -Force

# ---- installer ---------------------------------------------------------------
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found (winget install JRSoftware.InnoSetup)" }
& $iscc /Q "/DAppVersion=$Version" (Join-Path $PSScriptRoot "installer.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
$setup = Join-Path $PSScriptRoot "Output\CraneConvert-Setup-$Version.exe"
Write-Host ("Installer: {0} ({1:N1} MB)" -f $setup, ((Get-Item $setup).Length / 1MB))
