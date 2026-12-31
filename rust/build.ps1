# Компилира Share.dll и я поставя до плъгина, заедно с контролната ѝ сума.
# Нужни са Rust (rustup, x86_64-pc-windows-gnu) и zig в PATH; зависимостите са заключени в Cargo.lock.
param([switch]$SkipTests)
$ErrorActionPreference = 'Stop'
$target = if ($env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR } else { Join-Path $PSScriptRoot 'target' }
$crate = Join-Path $PSScriptRoot 'Cargo.toml'
if (-not $env:CC) {
    $env:CC = 'zig cc -target x86_64-windows-gnu'
    $env:AR = 'zig ar'
    $env:CRATE_CC_NO_DEFAULTS = '1'
    $env:CFLAGS = '-O2'
}
if (-not $SkipTests) {
    cargo test --locked --manifest-path $crate --target-dir $target
    if ($LASTEXITCODE) { throw 'Неуспешни тестове.' }
}
# Без локални пътища в библиотеката: на програмата не ѝ трябват, а издават името на потребителя.
$env:CARGO_ENCODED_RUSTFLAGS = "--remap-path-prefix=$PSScriptRoot=.$([char]0x1f)--remap-path-prefix=$env:USERPROFILE=~"
cargo build --locked --release --manifest-path $crate --target-dir $target
if ($LASTEXITCODE) { throw 'Неуспешна компилация.' }
$built = Join-Path $target 'release/Share.dll'
$text = [Text.Encoding]::GetEncoding(28591).GetString([IO.File]::ReadAllBytes($built))
if ($text -match '[A-Za-z]:[\\/]Users[\\/]') { throw 'В Share.dll има локален път.' }
$copy = Join-Path $PSScriptRoot '../Share.dll'
Copy-Item -LiteralPath $built -Destination $copy
Set-Content -LiteralPath "$copy.sha256" -Value (Get-FileHash -LiteralPath $copy -Algorithm SHA256).Hash -Encoding ascii
