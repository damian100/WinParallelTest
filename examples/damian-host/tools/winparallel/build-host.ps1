$ErrorActionPreference = 'Stop'
$sourceRoot = (Get-Location).Path
$buildDirectory = Join-Path $sourceRoot 'out/winparallel-host'
& cmake -S $sourceRoot -B $buildDirectory -G 'Visual Studio 17 2022' -A x64 -DBUILD_TESTING=ON
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$targets = @('damian-gui', 'v3_code_notes', 'pdb_test', 'session_state_test', 'desktop_session_restore_test')
& cmake --build $buildDirectory --config Release --target $targets
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($env:WINPARALLEL_PACKAGE_DIR) {
    foreach ($name in @('damian-gui.exe', 'msdia140.dll')) {
        Copy-Item -LiteralPath (Join-Path $buildDirectory "Release/$name") -Destination $env:WINPARALLEL_PACKAGE_DIR
    }
}
