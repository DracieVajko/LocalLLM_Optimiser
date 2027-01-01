//! Updates from GitHub releases.
//!
//! A release is one archive per system with the window and its engine. An update
//! swaps those parts as a whole. Settings, results and history live in the
//! per-user data folder, so they are never touched.
//!
//! Security: HTTPS only, fixed repository, the archive must match the SHA-256
//! file of the same release and may not contain absolute paths, `..` or links.
//! The checksum protects against damaged downloads; it is hosted next to the
//! archive, so it does not protect against a compromised GitHub account.

use crate::i18n::tr;
use crate::trf;
use std::path::{Component, Path, PathBuf};
use std::process::Command;

use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::engine::{checkout, find_on_path, quiet};

pub const REPOSITORY: &str = "DracieVajko/LocalLLM_Optimiser";
/// Written into release archives; its presence marks an updatable install.
pub const MARKER: &str = "RELEASE_VERSION";
const MAX_BYTES: u64 = 300 * 1024 * 1024;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Release {
    pub version: String,
    pub notes: String,
    pub page: String,
    pub archive_url: String,
    pub checksum_url: String,
}

/// How this copy was installed, which decides how it can be updated.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum InstallKind {
    /// Unpacked from a GitHub release.
    Release,
    /// A git checkout: updated with a fast-forward pull.
    Git,
    /// Something else (for example a downloaded source ZIP).
    Other,
}

pub fn install_kind(root: &Path) -> InstallKind {
    if root.join(".git").exists() {
        InstallKind::Git
    } else if marker_of(root).is_file() {
        InstallKind::Release
    } else {
        InstallKind::Other
    }
}

pub fn releases_page() -> String {
    format!("https://github.com/{REPOSITORY}/releases")
}

pub fn asset_name() -> String {
    let os = if cfg!(target_os = "windows") {
        "windows"
    } else if cfg!(target_os = "macos") {
        "macos"
    } else {
        "linux"
    };
    let ext = if cfg!(target_os = "windows") {
        "zip"
    } else {
        "tar.gz"
    };
    format!("llmoptimiser-{os}-{}.{ext}", std::env::consts::ARCH)
}

fn numbers(version: &str) -> Vec<u64> {
    version
        .trim()
        .trim_start_matches('v')
        .split(['.', '-', '+'])
        .map_while(|part| part.parse().ok())
        .collect()
}

pub fn is_newer(candidate: &str, current: &str) -> bool {
    let (mut a, mut b) = (numbers(candidate), numbers(current));
    let len = a.len().max(b.len());
    a.resize(len, 0);
    b.resize(len, 0);
    a > b
}

/// Read GitHub's "latest release" answer for this platform.
pub fn parse_release(value: &Value, asset: &str) -> Result<Release, String> {
    let text = |key: &str| value.get(key).and_then(Value::as_str).unwrap_or("");
    let tag = text("tag_name");
    if tag.is_empty() {
        return Err(match text("message") {
            "Not Found" => tr("No release has been published yet.").to_string(),
            "" => tr("GitHub returned an unexpected answer.").to_string(),
            message => format!("GitHub: {message}"),
        });
    }
    let prefix = format!("https://github.com/{REPOSITORY}/releases/download/");
    let find = |name: &str| {
        value
            .get("assets")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter(|item| item.get("name").and_then(Value::as_str) == Some(name))
            .filter_map(|item| item.get("browser_download_url").and_then(Value::as_str))
            .find(|url| url.starts_with(&prefix))
            .unwrap_or("")
            .to_string()
    };
    Ok(Release {
        version: tag.trim_start_matches('v').to_string(),
        notes: text("body").to_string(),
        page: format!("{}/tag/{tag}", releases_page()),
        archive_url: find(asset),
        checksum_url: find(&format!("{asset}.sha256")),
    })
}

/// A tool of the operating system by its full path, never from the current folder.
fn system_tool(name: &str) -> Result<Command, String> {
    if cfg!(windows) {
        let root = std::env::var("SystemRoot").unwrap_or_else(|_| "C:\\Windows".into());
        return Ok(quiet(format!("{root}\\System32\\{name}.exe")));
    }
    let found = find_on_path(&[name]);
    found.first().map(quiet).ok_or(trf!("The program {} is not installed.", name))
}

/// curl ships with Windows 10+, macOS and nearly every Linux desktop.
fn curl(url: &str, output: Option<&Path>) -> Result<Vec<u8>, String> {
    let mut command = system_tool("curl")?;
    command.args(["-sSL", "--proto", "=https", "--proto-redir", "=https"]);
    command.args(["--connect-timeout", "15", "--retry", "2"]);
    command.args(["--max-filesize", &MAX_BYTES.to_string()]);
    command.args(["-A", "llmoptimiser"]);
    if let Some(path) = output {
        command.args(["-f", "--max-time", "900", "-o"]).arg(path);
    } else {
        command.args(["--max-time", "30"]);
    }
    let result = command
        .arg("--")
        .arg(url)
        .output()
        .map_err(|exc| trf!("curl is not available: {}", exc))?;
    if !result.status.success() {
        let reason = String::from_utf8_lossy(&result.stderr).trim().to_string();
        return Err(trf!("Download failed. {}", reason));
    }
    Ok(result.stdout)
}

/// Ask GitHub for the newest release.
pub fn check() -> Result<Release, String> {
    let url = format!("https://api.github.com/repos/{REPOSITORY}/releases/latest");
    let body = curl(&url, None)?;
    let value: Value =
        serde_json::from_slice(&body).map_err(|_| tr("GitHub returned an unexpected answer."))?;
    parse_release(&value, &asset_name())
}

/// Compare `file` with the text of a `sha256sum` file.
pub fn verify(file: &Path, checksum: &str) -> Result<(), String> {
    let expected = checksum
        .split_whitespace()
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    if expected.len() != 64 || !expected.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(tr("The release has no valid checksum; nothing was installed.").to_string());
    }
    let bytes = std::fs::read(file).map_err(|exc| exc.to_string())?;
    let actual: String = Sha256::digest(&bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    if actual == expected {
        Ok(())
    } else {
        Err(tr("The download does not match its checksum; nothing was installed.").to_string())
    }
}

/// True for a relative path that stays inside the target folder.
pub fn is_safe_entry(entry: &str) -> bool {
    !entry.contains(':')
        && !entry.contains('\\')
        && Path::new(entry)
            .components()
            .all(|part| matches!(part, Component::Normal(_) | Component::CurDir))
}

fn tar(args: &[&str], archive: &Path, extra: &[&Path]) -> Result<Vec<u8>, String> {
    // On Windows the system copy also reads ZIP files.
    let result = system_tool("tar")?
        .args(args)
        .arg(archive)
        .args(extra)
        .output()
        .map_err(|exc| trf!("cannot unpack the update: {}", exc))?;
    if !result.status.success() {
        return Err(trf!(
            "cannot unpack the update: {}",
            String::from_utf8_lossy(&result.stderr).trim()
        ));
    }
    Ok(result.stdout)
}

fn has_link(folder: &Path) -> std::io::Result<bool> {
    for entry in std::fs::read_dir(folder)? {
        let entry = entry?;
        let kind = entry.file_type()?;
        if kind.is_symlink() || (kind.is_dir() && has_link(&entry.path())?) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Replace every top-level part of `to` with the one from `from`. The previous
/// part becomes `*.old`: a running program can be renamed but not overwritten.
/// When one part fails, the parts already replaced are put back.
pub fn swap(from: &Path, to: &Path) -> Result<(), String> {
    let mut done: Vec<(PathBuf, PathBuf)> = Vec::new();
    let result = (|| -> std::io::Result<()> {
        for entry in std::fs::read_dir(from)? {
            let entry = entry?;
            let target = to.join(entry.file_name());
            let mut old = with_old(&target);
            remove(&old);
            if old.exists() {
                // Still in use by another window; it goes at a later start.
                old.as_mut_os_string().push(format!("-{}", std::process::id()));
            }
            if target.exists() {
                rename(&target, &old)?;
            }
            done.push((target.clone(), old));
            rename(&entry.path(), &target)?;
        }
        Ok(())
    })();
    result.map_err(|error| {
        for (target, old) in done.iter().rev() {
            if old.exists() {
                remove(target);
                let _ = std::fs::rename(old, target);
            }
        }
        trf!("The update was not installed; the previous version stays. {}", error)
    })
}

/// Windows frees the files of a stopped program, or of a virus scan, a moment later.
fn rename(from: &Path, to: &Path) -> std::io::Result<()> {
    for _ in 0..20 {
        match std::fs::rename(from, to) {
            Err(error) if cfg!(windows) && error.kind() == std::io::ErrorKind::PermissionDenied => {
                std::thread::sleep(std::time::Duration::from_millis(250));
            }
            other => return other,
        }
    }
    std::fs::rename(from, to)
}

fn remove(path: &Path) {
    if path.is_dir() {
        let _ = std::fs::remove_dir_all(path);
    } else {
        let _ = std::fs::remove_file(path);
    }
}

fn with_old(path: &Path) -> PathBuf {
    let mut name = path.file_name().unwrap_or_default().to_os_string();
    name.push(".old");
    path.with_file_name(name)
}

/// The folder a release was unpacked to (the `.app` on macOS).
pub fn install_root() -> Option<PathBuf> {
    if let Some(root) = checkout() {
        return Some(root);
    }
    let exe = std::env::current_exe().ok()?;
    let depth = if cfg!(target_os = "macos") { 3 } else { 1 };
    exe.ancestors().nth(depth).map(Path::to_path_buf)
}

const PARTS: &[&str] = if cfg!(target_os = "macos") {
    &["Contents"]
} else if cfg!(windows) {
    &["LLMOptimiser.exe", "Add to Start menu.cmd", "engine", "LICENSE.txt", "README.txt", MARKER]
} else {
    &["llmoptimiser", "engine", "LICENSE.txt", "README.txt", "install.sh", "llmoptimiser.png", MARKER]
};

/// Remove the previous version left behind by [`swap`].
pub fn clean_old() {
    if let Ok(exe) = std::env::current_exe() {
        remove(&with_old(&exe));
    }
    let Some(root) = install_root().filter(|root| install_kind(root) == InstallKind::Release) else {
        return;
    };
    for entry in std::fs::read_dir(&root).into_iter().flatten().flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let old = PARTS.iter().any(|part| name.strip_prefix(part).is_some_and(|rest| rest.starts_with(".old")));
        // The number is the process of an update that was interrupted.
        let work = name.strip_prefix(".update-").is_some_and(|id| id.parse::<u32>().is_ok());
        if old || work {
            remove(&entry.path());
        }
    }
}

fn marker_of(root: &Path) -> PathBuf {
    if cfg!(target_os = "macos") {
        root.join("Contents/Resources").join(MARKER)
    } else {
        root.join(MARKER)
    }
}

/// Download, verify and unpack `release`. `before_swap` stops the engine, whose
/// files cannot be replaced while it runs.
pub fn install(release: &Release, root: &Path, before_swap: impl FnOnce()) -> Result<(), String> {
    if install_kind(root) != InstallKind::Release {
        return Err(tr("Only a copy unpacked from a release can be updated this way.").into());
    }
    with_release(release, root, |top| {
        before_swap();
        swap(top, root)
    })
}

/// Download, verify and unpack `release`, then hand its folder to `then`.
fn with_release(release: &Release, root: &Path, then: impl FnOnce(&Path) -> Result<(), String>) -> Result<(), String> {
    if release.archive_url.is_empty() || release.checksum_url.is_empty() {
        return Err(tr("This release has no download for your system.").into());
    }
    // Same folder as the app: same disk, so the swap is a plain rename.
    let work = root.join(format!(".update-{}", std::process::id()));
    std::fs::create_dir(&work).map_err(|e| trf!("The program folder cannot be written: {}", e))?;
    let result = (|| {
        let archive = work.join(asset_name());
        curl(&release.archive_url, Some(&archive))?;
        let sums = work.join("checksum");
        curl(&release.checksum_url, Some(&sums))?;
        verify(&archive, &std::fs::read_to_string(&sums).map_err(|e| e.to_string())?)?;
        let listing = tar(&["-tf"], &archive, &[])?;
        for entry in String::from_utf8_lossy(&listing).lines() {
            if !is_safe_entry(entry.trim()) {
                return Err(trf!("The update contains an unsafe path: {}", entry));
            }
        }
        let unpacked = work.join("files");
        std::fs::create_dir(&unpacked).map_err(|e| e.to_string())?;
        tar(&["-xf"], &archive, &[Path::new("-C"), &unpacked])?;
        let top = unpacked.join(if cfg!(target_os = "macos") { "LLMOptimiser.app" } else { "LLMOptimiser" });
        if !marker_of(&top).is_file() || has_link(&top).map_err(|e| e.to_string())? {
            return Err(tr("The update has an unexpected layout; nothing was installed.").into());
        }
        then(&top)
    })();
    remove(&work);
    result
}

/// Update a git checkout to `release`: its files, its Python packages and the
/// window. Refuses when tracked files were changed locally.
pub fn update_checkout(release: &Release, root: &Path, exe: &Path, before_swap: impl FnOnce()) -> Result<(), String> {
    let name = if cfg!(windows) { "git.exe" } else { "git" };
    let program = find_on_path(&[name]).into_iter().next().ok_or(tr("git is not installed."))?;
    let run = |program: &Path, args: &[&str]| -> Result<String, String> {
        let result = quiet(program)
            .current_dir(root)
            .args(args)
            .output()
            .map_err(|exc| trf!("{} could not be started: {}", program.display(), exc))?;
        if result.status.success() {
            Ok(String::from_utf8_lossy(&result.stdout).trim().to_string())
        } else {
            let text = String::from_utf8_lossy(&result.stderr).trim().to_string();
            Err(text.lines().last().unwrap_or_default().to_string())
        }
    };
    if !run(&program, &["status", "--porcelain", "--untracked-files=no"])?.is_empty() {
        return Err(tr("This copy has local changes, so it was not updated.").to_string());
    }
    let built = if cfg!(target_os = "macos") {
        "Contents/MacOS/LLMOptimiser"
    } else if cfg!(windows) {
        "LLMOptimiser.exe"
    } else {
        "llmoptimiser"
    };
    // The new window is downloaded and checked before anything changes.
    with_release(release, root, |top| {
        let window = top.join(built);
        if !window.is_file() {
            return Err(tr("The update has an unexpected layout; nothing was installed.").into());
        }
        let tag = format!("refs/tags/v{}", release.version);
        run(&program, &["fetch", "origin", &format!("{tag}:{tag}")])?;
        before_swap();
        run(&program, &["merge", "--ff-only", &tag])?;
        let python = root.join(if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" });
        if python.is_file() {
            run(&python, &["-m", "pip", "install", "--quiet", "-e", "."])?;
        }
        let old = with_old(exe);
        remove(&old);
        rename(exe, &old)
            .and_then(|()| rename(&window, exe).inspect_err(|_| drop(std::fs::rename(&old, exe))))
            .map_err(|error| trf!("The update was not installed; the previous version stays. {}", error))
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("llmoptimiser-{name}-{}-update", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn versions_compare_by_number() {
        assert!(is_newer("v0.10.0", "0.9.9"));
        assert!(is_newer("1.0", "0.9.9"));
        assert!(!is_newer("1.0.0", "1.0"));
        assert!(!is_newer("0.2.0", "0.2.1"));
        assert!(!is_newer("nonsense", "0.1.0"));
    }

    #[test]
    fn release_keeps_only_links_of_this_repository() {
        let good = format!("https://github.com/{REPOSITORY}/releases/download/v1.2.3/a.zip");
        let value = json!({"tag_name": "v1.2.3", "body": "notes", "assets": [
            {"name": "a.zip", "browser_download_url": good},
            {"name": "a.zip.sha256", "browser_download_url": "https://evil.example/a.zip.sha256"}
        ]});
        let release = parse_release(&value, "a.zip").unwrap();
        assert_eq!(release.version, "1.2.3");
        assert_eq!(release.archive_url, good);
        assert_eq!(release.checksum_url, "");
        let missing = parse_release(&json!({"message": "Not Found"}), "a.zip");
        assert!(missing.unwrap_err().contains("No release"));
    }

    #[test]
    fn unsafe_archive_paths_are_refused() {
        assert!(is_safe_entry("LLMOptimiser/scripts/run_cli.py"));
        assert!(is_safe_entry("./LLMOptimiser/"));
        for bad in ["../x", "LLMOptimiser/../../x", "/etc/x", "C:/x", "a\\..\\x"] {
            assert!(!is_safe_entry(bad), "{bad}");
        }
    }

    #[test]
    fn checksum_must_match() {
        let dir = temp("sum");
        let file = dir.join("a");
        std::fs::write(&file, b"abc").unwrap();
        let sum = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        assert!(verify(&file, &format!("{sum} *a")).is_ok());
        assert!(verify(&file, &sum.replace('b', "c")).is_err());
        assert!(verify(&file, "").is_err());
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn swap_replaces_whole_parts_and_keeps_other_files() {
        let dir = temp("swap");
        let (from, to) = (dir.join("from"), dir.join("to"));
        std::fs::create_dir_all(from.join("engine")).unwrap();
        std::fs::create_dir_all(to.join("engine")).unwrap();
        std::fs::write(from.join("engine/new"), "2").unwrap();
        std::fs::write(to.join("engine/stale"), "1").unwrap();
        std::fs::write(to.join("notes.txt"), "mine").unwrap();
        swap(&from, &to).unwrap();
        assert!(to.join("engine/new").is_file());
        assert!(!to.join("engine/stale").exists());
        assert!(to.join("engine.old/stale").is_file());
        assert_eq!(std::fs::read_to_string(to.join("notes.txt")).unwrap(), "mine");
        std::fs::remove_dir_all(dir).ok();
    }

    /// Needs the internet: `cargo test --release -- --ignored update`.
    #[test]
    #[ignore = "downloads the latest release from GitHub"]
    fn the_latest_release_replaces_an_older_copy() {
        let dir = temp("real");
        std::fs::create_dir_all(dir.join("engine")).unwrap();
        std::fs::create_dir_all(marker_of(&dir).parent().unwrap()).unwrap();
        std::fs::write(marker_of(&dir), "0.0.1").unwrap();
        std::fs::write(dir.join("engine/stale"), "old").unwrap();
        std::fs::write(dir.join("mine.txt"), "mine").unwrap();
        let release = check().unwrap();
        assert!(is_newer(&release.version, "0.0.1"));
        let mut stopped = false;
        install(&release, &dir, || stopped = true).unwrap();
        assert!(stopped);
        assert_eq!(std::fs::read_to_string(marker_of(&dir)).unwrap().trim().trim_start_matches('v'), release.version);
        assert!(!dir.join("engine/stale").exists());
        assert_eq!(std::fs::read_to_string(dir.join("mine.txt")).unwrap(), "mine");
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    #[ignore = "downloads the latest release from GitHub"]
    fn the_latest_release_updates_a_git_checkout() {
        let dir = temp("git");
        let git = |args: &[&str]| assert!(Command::new("git").current_dir(&dir).args(args).status().unwrap().success(), "{args:?}");
        let release = check().unwrap();
        git(&["clone", "--quiet", &format!("https://github.com/{REPOSITORY}"), "."]);
        git(&["checkout", "--quiet", "-B", "old", &format!("v{}~1", release.version)]);
        let exe = dir.join("window.exe");
        std::fs::write(&exe, "old").unwrap();
        update_checkout(&release, &dir, &exe, || ()).unwrap();
        assert!(std::fs::metadata(&exe).unwrap().len() > 1_000_000);
        let source = std::fs::read_to_string(dir.join("lm_optimizer/__init__.py")).unwrap();
        assert!(source.contains(&format!("\"{}\"", release.version)));
        // Work of the owner is never overwritten.
        std::fs::write(dir.join("README.md"), "mine").unwrap();
        assert!(update_checkout(&release, &dir, &exe, || panic!("changed")).is_err());
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn install_kind_is_detected() {
        let dir = temp("kind");
        assert_eq!(install_kind(&dir), InstallKind::Other);
        std::fs::create_dir_all(marker_of(&dir).parent().unwrap()).unwrap();
        std::fs::write(marker_of(&dir), "1.0.0").unwrap();
        assert_eq!(install_kind(&dir), InstallKind::Release);
        std::fs::create_dir(dir.join(".git")).unwrap();
        assert_eq!(install_kind(&dir), InstallKind::Git);
        std::fs::remove_dir_all(dir).ok();
    }
}
