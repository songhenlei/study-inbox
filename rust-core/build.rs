use std::{env, path::PathBuf, process::Command};

fn main() {
    if env::var("CARGO_CFG_TARGET_OS").unwrap() != "windows" {
        return;
    }
    println!("cargo:rerun-if-changed=app.rc");
    println!("cargo:rerun-if-changed=../web/icons/coursesail.ico");
    println!("cargo:rerun-if-env-changed=RC");
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let (object, mut compiler) = if env::var("CARGO_CFG_TARGET_ENV").unwrap() == "msvc" {
        let resource = out.join("app.res");
        let mut rc = Command::new(env::var_os("RC").map(PathBuf::from).unwrap_or_else(sdk_rc));
        rc.args(["/nologo", "/fo"]).arg(&resource).arg("app.rc");
        (resource, rc)
    } else {
        let resource = out.join("app.o");
        let mut rc = Command::new(env::var_os("RC").unwrap_or_else(|| "windres".into()));
        rc.args(["-i", "app.rc", "-O", "coff", "-o"]).arg(&resource);
        (resource, rc)
    };
    let status = compiler.status().expect("Windows resource compiler missing (set RC)");
    assert!(status.success(), "failed to compile app.rc");
    println!("cargo:rustc-link-arg={}", object.display());
}

fn sdk_rc() -> PathBuf {
    #[cfg(windows)]
    if let Some(sdk) = find_msvc_tools::find_windows_sdk(&env::var("CARGO_CFG_TARGET_ARCH").unwrap())
        && let Some(rc) = sdk.path().map(|dir| dir.join("rc.exe")).find(|p| p.is_file())
    {
        return rc;
    }
    PathBuf::from("rc.exe")
}
