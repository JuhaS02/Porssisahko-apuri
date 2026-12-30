"""Windows integration: desktop / Start menu shortcuts and start-at-login.

- Shortcuts are .lnk files created through PowerShell's WScript.Shell COM object
  (no extra Python packages needed). They run the app with pythonw.exe, so no
  black console window appears.
- Start-at-login uses the per-user registry key
  HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run (visible and switchable
  in Task Manager → Startup apps). It starts the app minimised.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

APP_NAME = "Pörssisähkö-apuri"
APP_DIR = Path(__file__).resolve().parent
MAIN = APP_DIR / "main.py"
ICON = APP_DIR / "icon.ico"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "PorssisahkoApuri"

IS_WINDOWS = sys.platform.startswith("win")


def gui_python() -> str:
    """pythonw.exe next to the current interpreter (no console window)."""
    exe = Path(sys.executable)
    for name in ("pythonw.exe", "pythonw"):
        cand = exe.with_name(name)
        if cand.exists():
            return str(cand)
    return str(exe)


def launch_command(minimized: bool = False) -> str:
    cmd = f'"{gui_python()}" "{MAIN}"'
    return cmd + " --minimized" if minimized else cmd


# --------------------------------------------------------------------------- #
# Shortcuts
# --------------------------------------------------------------------------- #
_PS_CREATE = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in $env:PA_FOLDERS.Split(',')) {
    $dir = [Environment]::GetFolderPath($folder)
    $lnk = $shell.CreateShortcut((Join-Path $dir ($env:PA_NAME + '.lnk')))
    $lnk.TargetPath = $env:PA_TARGET
    $lnk.Arguments = $env:PA_ARGS
    $lnk.WorkingDirectory = $env:PA_DIR
    $lnk.IconLocation = $env:PA_ICON + ',0'
    $lnk.Description = 'Porssisahkon hinnat ja paivittaiset sahkopostit'
    $lnk.Save()
}
"""

_PS_REMOVE = r"""
foreach ($folder in $env:PA_FOLDERS.Split(',')) {
    $p = Join-Path ([Environment]::GetFolderPath($folder)) ($env:PA_NAME + '.lnk')
    if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
}
"""


def _powershell(script: str, folders: list) -> None:
    # Values go through environment variables so paths with ä/ö or spaces are safe.
    env = dict(os.environ, PA_FOLDERS=",".join(folders), PA_NAME=APP_NAME,
               PA_TARGET=gui_python(), PA_ARGS=f'"{MAIN}"', PA_DIR=str(APP_DIR), PA_ICON=str(ICON))
    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        env=env, capture_output=True, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "PowerShell failed")


def create_shortcuts(desktop: bool = True, start_menu: bool = True) -> None:
    """Create desktop and/or Start menu shortcuts (Start menu makes it searchable)."""
    _require_windows()
    folders = [f for f, on in (("Desktop", desktop), ("Programs", start_menu)) if on]
    _powershell(_PS_CREATE, folders)


def remove_shortcuts() -> None:
    _require_windows()
    _powershell(_PS_REMOVE, ["Desktop", "Programs"])


# --------------------------------------------------------------------------- #
# Start at login
# --------------------------------------------------------------------------- #
def autostart_enabled() -> bool:
    if not IS_WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_VALUE)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    _require_windows()
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, launch_command(minimized=True))
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass


def _require_windows():
    if not IS_WINDOWS:
        raise RuntimeError("Shortcuts and autostart are only set up automatically on Windows.")


# --------------------------------------------------------------------------- #
# Window / taskbar icon
# --------------------------------------------------------------------------- #
def set_app_id() -> None:
    """Give the process its own taskbar identity so Windows shows our icon,
    not the generic Python one. Must run before the window is created."""
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PorssisahkoApuri.App")
        except Exception:
            pass


def apply_window_icon(root) -> None:
    try:
        if IS_WINDOWS and ICON.exists():
            root.iconbitmap(default=str(ICON))
        else:
            import tkinter as tk
            png = APP_DIR / "icon.png"
            if png.exists():
                img = tk.PhotoImage(file=str(png)).subsample(8, 8)
                root.iconphoto(True, img)
                root._icon_ref = img  # keep a reference
    except Exception:
        pass
