"""Small per-user installer for the bundled Jarvis Windows application."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import zipfile
import base64
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from jarvis_brand import draw_mirror_j


def payload_path() -> Path:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return root / "JarvisPayload.zip"


class Installer:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("J.A.R.V.I.S. Desktop Setup")
        root.geometry("540x300")
        root.resizable(False, False)
        icon_path = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "jarvis.ico"
        if icon_path.is_file():
            try:
                root.iconbitmap(str(icon_path))
            except tk.TclError:
                pass
        root.configure(bg="#08172b")
        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background="#08172b")
        style.configure("TLabel", background="#08172b", foreground="#d7e8fa", font=("Segoe UI", 10))
        style.configure("Title.TLabel", background="#08172b", foreground="#d9edff", font=("Segoe UI", 18, "bold"))
        style.configure("TButton", background="#1a3557", foreground="#e8f3ff", padding=(12, 7))
        style.map("TButton", background=[("active", "#316fa8")], foreground=[("active", "#ffffff")])
        style.configure("TEntry", fieldbackground="#10243d", foreground="#e8f3ff", insertcolor="#d9edff")
        style.configure("TCheckbutton", background="#08172b", foreground="#d7e8fa")
        frame = ttk.Frame(root, padding=22)
        frame.pack(fill="both", expand=True)
        brand = ttk.Frame(frame)
        brand.pack(anchor="w")
        mark = tk.Canvas(brand, width=48, height=48, bg="#08172b", highlightthickness=0)
        draw_mirror_j(mark, 48, "#08172b")
        mark.pack(side="left", padx=(0, 10))
        ttk.Label(brand, text="J.A.R.V.I.S. DESKTOP", style="Title.TLabel").pack(side="left")
        ttk.Label(frame, text="Install the local desktop assistant for this Windows account.").pack(anchor="w", pady=(5, 16))
        row = ttk.Frame(frame)
        row.pack(fill="x")
        default = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Programs" / "Jarvis"
        self.destination = tk.StringVar(value=str(default))
        ttk.Entry(row, textvariable=self.destination).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse…", command=self.browse).pack(side="left", padx=(8, 0))
        self.desktop_link = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, text="Create a desktop shortcut", variable=self.desktop_link).pack(anchor="w", pady=(12, 8))
        self.status = ttk.Label(frame, text="Your files and API keys remain in your Windows profile.")
        self.status.pack(anchor="w", pady=(0, 8))
        self.progress = ttk.Progressbar(frame, mode="indeterminate")
        self.progress.pack(fill="x")
        self.install_button = ttk.Button(frame, text="Install Jarvis", command=self.install)
        self.install_button.pack(anchor="e", pady=(14, 0))

    def browse(self):
        path = filedialog.askdirectory(initialdir=self.destination.get(), title="Choose an installation folder")
        if path:
            self.destination.set(path)

    def install(self):
        target = Path(self.destination.get()).expanduser()
        try:
            target = target.resolve()
            if not str(target).strip() or target == Path(target.anchor):
                raise ValueError("Choose a normal installation folder.")
            archive = payload_path()
            if not archive.is_file():
                raise FileNotFoundError("Jarvis application files are missing from this setup package.")
        except Exception as exc:
            messagebox.showerror("Jarvis Setup", str(exc), parent=self.root)
            return
        self.install_button.configure(state="disabled")
        self.progress.start(12)
        self.status.configure(text="Closing Jarvis and preparing the update…")
        threading.Thread(target=self._prepare_install, args=(archive, target), daemon=True).start()

    @staticmethod
    def _close_running_jarvis(target: Path):
        """Close only Jarvis processes running from this installation directory."""
        if os.name != "nt":
            return
        windows = Path(os.environ.get("WINDIR", r"C:\Windows"))
        powershell = windows / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not powershell.is_file():
            raise FileNotFoundError("PowerShell is required to close the running Jarvis indexer before updating.")
        script = r"""
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath($env:JARVIS_INSTALL_TARGET).TrimEnd('\') + '\'
$names = @('Jarvis', 'JarvisIndexer', 'JarvisSetup')
function Find-JarvisProcess {
  @(Get-Process -Name $names -ErrorAction SilentlyContinue | Where-Object {
    $_.Path -and $_.Path.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)
  })
}
$running = Find-JarvisProcess
foreach ($item in $running | Where-Object { $_.ProcessName -eq 'Jarvis' }) {
  $process = Get-Process -Id $item.Id -ErrorAction SilentlyContinue
  if ($process -and $process.MainWindowHandle -ne 0) { [void]$process.CloseMainWindow() }
}
$deadline = (Get-Date).AddSeconds(8)
do {
  Start-Sleep -Milliseconds 250
  $running = Find-JarvisProcess
} while ($running.Count -gt 0 -and (Get-Date) -lt $deadline)
foreach ($item in $running) { Stop-Process -Id $item.Id -Force -ErrorAction Stop }
Start-Sleep -Milliseconds 350
if ((Find-JarvisProcess).Count -gt 0) { throw 'Jarvis is still using files in the install folder. Close it and retry.' }
"""
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        environment = os.environ.copy()
        environment["JARVIS_INSTALL_TARGET"] = str(target)
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip() or "Close Jarvis and retry the update."
            raise RuntimeError(detail)

    def _prepare_install(self, archive: Path, target: Path):
        try:
            self._close_running_jarvis(target)
            self.root.after(0, lambda: self.status.configure(text="Installing application files…"))
            self._extract(archive, target)
        except Exception as exc:
            self.root.after(0, self._finish, target, None, str(exc))

    def _extract(self, archive: Path, target: Path):
        try:
            target.mkdir(parents=True, exist_ok=True)
            root = target.resolve()
            with zipfile.ZipFile(archive) as bundle:
                for item in bundle.infolist():
                    destination = (root / item.filename).resolve()
                    if destination != root and root not in destination.parents:
                        raise ValueError("The installer archive contains an invalid path.")
                bundle.extractall(root)
            app = root / "Jarvis.exe"
            if not app.is_file():
                raise FileNotFoundError("Jarvis.exe is missing from the application package.")
            self.root.after(0, self._finish, root, app, None)
        except Exception as exc:
            self.root.after(0, self._finish, target, None, str(exc))

    def _finish(self, target: Path, app: Path | None, error: str | None):
        self.progress.stop()
        self.install_button.configure(state="normal")
        if error:
            self.status.configure(text="Installation stopped.")
            messagebox.showerror("Jarvis Setup", error, parent=self.root)
            return
        try:
            start_menu = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            shortcut_path = start_menu / "J.A.R.V.I.S. Desktop.lnk"
            self._make_shortcut(shortcut_path, app, target)
            if self.desktop_link.get():
                desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "J.A.R.V.I.S. Desktop.lnk"
                self._make_shortcut(desktop, app, target)
        except Exception:
            pass
        self.status.configure(text="Jarvis is installed. Launching…")
        try:
            subprocess.Popen([str(app)], cwd=target)
        except OSError as exc:
            messagebox.showerror("Jarvis Setup", f"Installed, but could not launch Jarvis:\n{exc}", parent=self.root)
        self.root.after(900, self.root.destroy)

    @staticmethod
    def _make_shortcut(path: Path, app: Path, working: Path):
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut(" + quote(path) + ");"
                  "$s.TargetPath=" + quote(app) + ";$s.WorkingDirectory=" + quote(working) + ";$s.Save()")
        subprocess.run([str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"),
                        "-NoProfile", "-NonInteractive", "-Command", script],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    window = tk.Tk()
    Installer(window)
    window.mainloop()
