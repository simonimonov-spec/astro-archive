# Компилиране на библиотеките за локалното копие на Beta 2.
# Използва инструментите в ../../Workspace/RustTools, ако ги има (без мрежа),
# иначе инсталирания Rust (rustup, x86_64-pc-windows-gnu) и zig от PATH.
param([string]$TestFilter = '', [string[]]$Only = @())
$ErrorActionPreference = 'Stop'
$tools = Join-Path $PSScriptRoot '../../Workspace/RustTools'
$offline = @()
if (Test-Path -LiteralPath "$tools/cargo/bin/cargo.exe") {
    $env:RUSTUP_HOME = (Resolve-Path "$tools/rustup").Path
    $env:CARGO_HOME = (Resolve-Path "$tools/cargo").Path
    $env:PATH = "$env:CARGO_HOME\bin;$env:PATH"
    $target = Join-Path $tools 'build'
    $offline = @('--offline')
} else {
    $target = if ($env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR } else { Join-Path $PSScriptRoot 'target' }
}
# Без локални пътища в библиотеките (съобщенията при грешка показват само относителни пътища).
$home_ = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$env:CARGO_ENCODED_RUSTFLAGS = "--remap-path-prefix=$home_=.$([char]0x1f)--remap-path-prefix=$env:USERPROFILE=~"  # пътят има интервал

# C кодът (SQLite в rusqlite, zstd) се компилира със zig cc.
if (-not $env:CC) {
    $zig = Join-Path $tools 'zig-x86_64-windows-0.15.2'
    if (Test-Path -LiteralPath "$zig/zig.exe") { $env:PATH = "$zig;$env:PATH" }
    if (Get-Command zig -ErrorAction SilentlyContinue) {
        $env:CC = 'zig cc -target x86_64-windows-gnu'
        $env:AR = 'zig ar'
        $env:CRATE_CC_NO_DEFAULTS = '1'
        $cache = if (Test-Path -LiteralPath $tools) { $tools } else { $target }
        $env:ZIG_GLOBAL_CACHE_DIR = Join-Path $cache 'zig-cache'
        $env:ZIG_LOCAL_CACHE_DIR = Join-Path $cache 'zig-local'
        if (-not $env:CFLAGS) { $env:CFLAGS = '-O2 -ffunction-sections -fdata-sections' }
    }
}

$crates = 'Core', 'Archive', 'Imaging', 'Storage'
if ($Only.Count) { $crates = $crates | Where-Object { $Only -contains $_ } }
foreach ($name in $crates) {
    $crate = Join-Path $PSScriptRoot "$name/Cargo.toml"
    if (-not (Test-Path -LiteralPath $crate)) { continue }
    cargo test --locked @offline --manifest-path $crate --target-dir $target $TestFilter
    if ($LASTEXITCODE) { throw "Неуспешни тестове на $name." }
    if ($TestFilter) { continue }
    cargo build --locked @offline --release --manifest-path $crate --target-dir $target
    if ($LASTEXITCODE) { throw "Неуспешна компилация на $name.dll." }
    $built = Join-Path $target "release/$name.dll"
    $copy = Join-Path $PSScriptRoot "$name.dll"
    $builtHash = (Get-FileHash -LiteralPath $built -Algorithm SHA256).Hash
    Copy-Item -LiteralPath $built -Destination $copy
    if ((Get-FileHash -LiteralPath $copy -Algorithm SHA256).Hash -ne $builtHash) {
        throw "Копието на $name.dll не съвпада с компилирания файл."
    }
    Set-Content -LiteralPath "$copy.sha256" -Value $builtHash -Encoding ascii
}

# Инсталаторът. Без ключа на проекта (Tools/describe_release.py key) не би приел нито едно издание.
if (-not $Only.Count -or $Only -contains 'Installer') {
    $folder = Join-Path $PSScriptRoot 'Installer'
    if ((Get-Content -Raw -LiteralPath "$folder/key.pub").Trim() -match '^0+$') {
        Write-Warning 'Installer: няма ключ, пропуска се.'
    } else {
        Remove-Item Env:ASTRO_SETUP_TEST_KEY -ErrorAction SilentlyContinue  # иначе излиза пробен инсталатор
        Push-Location $folder
        try {
            cargo test --locked @offline --target-dir $target $TestFilter
            if ($LASTEXITCODE) { throw 'Неуспешни тестове на Installer.' }
            if (-not $TestFilter) {
                cargo build --locked @offline --release --target-dir $target
                if ($LASTEXITCODE) { throw 'Неуспешна компилация на инсталатора.' }
                Copy-Item -LiteralPath (Join-Path $target 'release/AstroArchiveSetup.exe') -Destination (Join-Path $PSScriptRoot '../Tools/AstroArchiveSetup.exe')
            }
        } finally { Pop-Location }
    }
}
