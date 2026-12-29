//! The WScript.Shell Arguments property loses characters outside the ANSI code page.
use anyhow::{Context, Result, ensure};
use std::path::Path;
use windows::{
    Win32::{
        Globalization::GetACP,
        System::Com::{
            CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED, CoCreateInstance, CoInitializeEx,
            CoUninitialize, IPersistFile, STGM_READ,
        },
        UI::{
            Shell::{IShellLinkW, SLGP_RAWPATH, ShellLink},
            WindowsAndMessaging::SW_SHOWMINNOACTIVE,
        },
    },
    core::{HSTRING, Interface},
};

const MARKER: &str = "Agent Mail Manager (login v1)";

struct Apartment;
impl Drop for Apartment {
    fn drop(&mut self) {
        // SAFETY: each successful initialization (including S_FALSE) is balanced on this thread.
        unsafe { CoUninitialize() }
    }
}

pub(super) fn write_or_verify(file: &Path, exe: &Path, args: &str, create: bool) -> Result<()> {
    run(file, exe, args, create).with_context(|| {
        // SAFETY: GetACP has no preconditions.
        format!("Agent Mail shortcut {} (ACP {})", file.display(), unsafe {
            GetACP()
        })
    })
}

fn run(file: &Path, exe: &Path, args: &str, create: bool) -> Result<()> {
    let path = HSTRING::from(file.as_os_str());
    let target = HSTRING::from(exe.as_os_str());
    let mut buf = vec![0u16; 32768];
    // SAFETY: interfaces remain on this thread and drop before the apartment.
    // Input HSTRINGs are NUL terminated. Getters receive the full writable slice.
    unsafe {
        CoInitializeEx(None, COINIT_APARTMENTTHREADED)
            .ok()
            .context("Initialize COM")?;
        let _apartment = Apartment;
        if create {
            let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)?;
            link.SetPath(&target).context("Set TargetPath")?;
            link.SetArguments(&HSTRING::from(args))
                .context("Set Arguments")?;
            link.SetDescription(&HSTRING::from(MARKER))
                .context("Set Description")?;
            link.SetShowCmd(SW_SHOWMINNOACTIVE)?;
            link.cast::<IPersistFile>()?
                .Save(&path, true)
                .context("Save shortcut")?;
        }
        let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)?;
        link.cast::<IPersistFile>()?
            .Load(&path, STGM_READ)
            .context("Load shortcut")?;
        link.GetDescription(&mut buf).context("Read Description")?;
        ensure!(value(&buf)? == MARKER, "Description mismatch");
        link.GetPath(&mut buf, std::ptr::null_mut(), SLGP_RAWPATH.0 as u32)
            .context("Read TargetPath")?;
        let actual = value(&buf)?;
        let expected = exe.to_str().context("Invalid executable path")?;
        // ShellLink expands 8.3 directory names. Expand only the expected spelling,
        // without resolving junctions such as Scoop's current directory.
        if !actual.eq_ignore_ascii_case(expected) {
            let n = windows::Win32::Storage::FileSystem::GetLongPathNameW(&target, Some(&mut buf))
                as usize;
            ensure!(
                n > 0
                    && n < buf.len()
                    && actual.eq_ignore_ascii_case(&String::from_utf16(&buf[..n])?),
                "TargetPath mismatch"
            );
        }
        link.GetArguments(&mut buf).context("Read Arguments")?;
        ensure!(value(&buf)? == args, "Arguments mismatch");
    }
    Ok(())
}

fn value(buf: &[u16]) -> Result<String> {
    let end = buf
        .iter()
        .position(|&c| c == 0)
        .context("Unterminated shortcut field")?;
    Ok(String::from_utf16(&buf[..end])?)
}
