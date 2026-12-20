# Компилиране на библиотеките за локалното копие на Beta 2.
param([string]$TestFilter = '')
$ErrorActionPreference = 'Stop'
$tools = Join-Path $PSScriptRoot '../../Workspace/RustTools'
$manifest = Join-Path $PSScriptRoot 'Core/Cargo.toml'
$target = Join-Path $tools 'build'
if (Test-Path -LiteralPath "$tools/cargo/bin/cargo.exe") {
    $env:RUSTUP_HOME = (Resolve-Path "$tools/rustup").Path
    $env:CARGO_HOME = (Resolve-Path "$tools/cargo").Path
    $env:PATH = "$env:CARGO_HOME\bin;$env:PATH"
}
# Без локални пътища в библиотеките (съобщенията при грешка показват само относителни пътища).
$home_ = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$env:CARGO_ENCODED_RUSTFLAGS = "--remap-path-prefix=$home_=.$([char]0x1f)--remap-path-prefix=$env:USERPROFILE=~"  # пътят има интервал
cargo test --locked --offline --manifest-path $manifest --target-dir $target $TestFilter
if ($LASTEXITCODE) { throw 'Неуспешни тестове на Core.' }
cargo build --locked --offline --release --manifest-path $manifest --target-dir $target
if ($LASTEXITCODE) { throw 'Неуспешна компилация на Core.dll.' }

$source = Join-Path $target 'release/Core.dll'
$dll = Join-Path $PSScriptRoot 'Core.dll'
$hash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
Copy-Item -LiteralPath $source -Destination $dll
if ((Get-FileHash -LiteralPath $dll -Algorithm SHA256).Hash -ne $hash) {
    throw 'Копието на Core.dll не съвпада с компилирания файл.'
}
Set-Content -LiteralPath "$dll.sha256" -Value $hash -Encoding ascii

if (-not $TestFilter) {
    $zig = Join-Path $tools 'zig-x86_64-windows-0.15.2'
    if ((Test-Path -LiteralPath "$zig/zig.exe") -and -not $env:CC) {
        $env:PATH = "$zig;$env:PATH"
        $env:CC = 'zig cc -target x86_64-windows-gnu'
        $env:AR = 'zig ar'
        $env:CRATE_CC_NO_DEFAULTS = '1'
        $env:ZIG_GLOBAL_CACHE_DIR = Join-Path $tools 'zig-cache'
        $env:ZIG_LOCAL_CACHE_DIR = Join-Path $tools 'zig-local'
        if (-not $env:CFLAGS) { $env:CFLAGS = '-O2 -ffunction-sections -fdata-sections' }
    }
    foreach ($name in 'Archive', 'Imaging') {
        $crate = Join-Path $PSScriptRoot "$name/Cargo.toml"
        cargo test --locked --offline --manifest-path $crate --target-dir $target
        if ($LASTEXITCODE) { throw "Неуспешни тестове на $name." }
        cargo build --locked --offline --release --manifest-path $crate --target-dir $target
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
}
