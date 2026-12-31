//! Puts the logo, the manifest and the version in the .exe, with the resource compiler of zig
//! (the same zig that Rust/build.ps1 uses for the C code).
use std::{env, path::Path, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=res");
    println!("cargo:rerun-if-changed=../../Interface/assets/logo.ico");
    println!("cargo:rerun-if-env-changed=ASTRO_SETUP_TEST_KEY");
    let out = Path::new(&env::var("OUT_DIR").unwrap()).join("setup.obj");
    let done = Command::new("zig").args(["rc", "/:auto-includes", "none", "/:output-format", "coff", "/:target", "x64", "--"])
        .arg("res/setup.rc").arg(&out).status().expect("zig is needed for the icon");
    assert!(done.success(), "zig rc");
    println!("cargo:rustc-link-arg-bins={}", out.display());
}
