"""A small, local, read-only Jarvis file-search prototype."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import sqlite3
import socket
import ipaddress
import queue
import subprocess
import tempfile
import urllib.error
import urllib.request
import threading
import time
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse, unquote


TEXT_EXTENSIONS = {
    ".c", ".cfg", ".cpp", ".cs", ".css", ".csv", ".go", ".h", ".html",
    ".ini", ".java", ".js", ".jsx", ".json", ".log", ".md", ".php",
    ".ps1", ".py", ".rb", ".rs", ".rst", ".sh", ".sql", ".toml", ".ts",
    ".tsx", ".txt", ".xml", ".yaml", ".yml",
}
DOCUMENT_EXTENSIONS = {".docm", ".docx", ".epub", ".odp", ".ods", ".odt", ".pdf", ".pptm", ".pptx", ".xlsm", ".xlsx", ".zip"}
IMAGE_EXTENSIONS = {".bmp", ".gif", ".heic", ".heif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
OCR_EXTENSIONS = {".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff"}
# Index all directory names, including installed applications and games. Windows
# protected locations are attempted too; unreadable entries are reported as scan errors.
SKIP_DIRS: set[str] = set()
MAX_FILE_BYTES = 256_000
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_IMAGE_BYTES = 20 * 1024 * 1024
RESCAN_SECONDS = 120
STOP_WORDS = {
    "a", "an", "and", "are", "about", "all", "any", "can", "could", "document",
    "documents", "file", "files", "find", "folder", "folders", "for", "from", "get",
    "give", "in", "is", "it", "list", "locate", "look", "me", "my", "of", "on",
    "open", "or", "please", "search", "show", "that", "the", "this", "to", "where",
    "which", "with",
}
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024


def search_database(db: sqlite3.Connection, query: str, limit: int = 25) -> list[dict]:
    """Search names, full paths, and extracted content; prefer exact name/path hits."""
    terms = [term for term in re.findall(r"[a-z0-9]+", query.casefold())
             if len(term) > 1 and term not in STOP_WORDS]
    if not terms:
        return []
    columns = {row[1] for row in db.execute("PRAGMA table_info(files)")}
    kind_column = "f.kind" if "kind" in columns else "'file'"
    phrase = " ".join(terms)
    ranked = """SELECT f.name, f.relative, f.path, f.size, f.kind,
            snippet(files_fts, 2, '', '', ' … ', 28), bm25(files_fts, 6.0, 3.0, 1.0)
        FROM files_fts JOIN files AS f ON f.id=files_fts.rowid
        WHERE files_fts MATCH ?
        ORDER BY CASE WHEN lower(f.name)=? THEN 0
                      WHEN instr(lower(f.name),?)>0 THEN 1
                      WHEN instr(lower(f.relative),?)>0 THEN 2 ELSE 3 END,
                 bm25(files_fts, 6.0, 3.0, 1.0), f.name COLLATE NOCASE
        LIMIT ?"""
    if kind_column != "f.kind":
        ranked = ranked.replace("f.kind", kind_column)
    expressions = [" AND ".join(f'"{term}"*' for term in terms)]
    if len(terms) > 1:
        expressions.append(" OR ".join(f'"{term}"*' for term in terms))
    rows = []
    for expression in expressions:
        try:
            rows = db.execute(ranked, (expression, phrase, phrase, phrase, max(limit * 20, 500))).fetchall()
        except sqlite3.OperationalError:
            continue
        if rows:
            break
    results = []
    for name, relative, path, size, kind, snippet_text, rank in rows:
        try:
            target = Path(path)
            if (kind == "folder" and not target.is_dir()) or (kind != "folder" and not target.is_file()):
                continue
        except OSError:
            continue
        results.append({"name": name, "relative": relative, "path": path, "size": size,
                        "kind": kind, "snippet": ("Folder name match" if kind == "folder" else snippet_text or "Filename match"),
                        "score": int(-rank * 1_000_000)})
        if len(results) >= limit:
            break
    return results


class WindowsOcr:
    """Persistent bridge to the built-in, on-device Windows OCR engine."""

    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.output_queue = None
        self.ready = False
        self.error = "Windows OCR is unavailable on this system."
        self.start()

    def start(self, timeout: float = 8) -> bool:
        if os.name != "nt":
            return False
        shell = shutil.which("powershell.exe") or shutil.which("powershell")
        asset_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        script = asset_dir / "ocr_worker.ps1"
        if not shell or not script.is_file():
            self.error = "PowerShell OCR helper was not found."
            return False
        try:
            self.process = subprocess.Popen(
                [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.output_queue = queue.Queue()
            threading.Thread(target=self._pump_stdout, args=(self.process, self.output_queue), daemon=True).start()
            ready = self._read_message(timeout=timeout)
            self.ready = bool(ready.get("ready"))
            self.error = str(ready.get("error", ""))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.error = str(exc)
            self.ready = False
        return self.ready

    @staticmethod
    def _pump_stdout(process, output_queue) -> None:
        try:
            for line in process.stdout:
                output_queue.put(line)
        finally:
            output_queue.put(None)

    def _read_message(self, timeout: float) -> dict:
        # Windows PowerShell may emit incidental WinRT objects on stdout; skip
        # those lines and wait for the worker's JSON response.
        deadline = time.monotonic() + timeout
        for _ in range(100):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("OCR worker did not respond before the timeout")
            try:
                line = self.output_queue.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError("OCR worker did not respond before the timeout") from exc
            if not line:
                raise OSError("OCR worker closed its output stream")
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and ("ready" in message or "text" in message or "error" in message):
                return message
        raise ValueError("OCR worker did not return a JSON response")

    def recognize(self, path: Path) -> str:
        with self.lock:
            if not self.ready or self.process is None or self.process.poll() is not None:
                return ""
            try:
                self.process.stdin.write(json.dumps({"path": str(path)}) + "\n")
                self.process.stdin.flush()
                response = self._read_message(timeout=6)
                self.error = str(response.get("error", ""))
                return str(response.get("text", ""))[:MAX_FILE_BYTES]
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                error = str(exc)
                self.ready = False
                self.error = error
                if self.process and self.process.poll() is None:
                    self.process.terminate()
                self.process = None
                self.start()
                if self.ready:
                    self.error = f"OCR worker recovered after a response error: {error}"
                return ""

    def close(self) -> None:
        if self.process and self.process.poll() is None:
            try:
                self.process.stdin.close()
                self.process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                self.process.terminate()


def ocr_image_bytes(ocr: WindowsOcr, data: bytes, suffix: str) -> str:
    if not data or len(data) > 5 * 1024 * 1024:
        return ""
    suffix = suffix.casefold()
    if suffix not in OCR_EXTENSIONS:
        suffix = ".png"
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="jarvis-image-", suffix=suffix, delete=False) as temp:
            temp.write(data)
            temp_path = Path(temp.name)
        return ocr.recognize(temp_path)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


def extract_pdf_text(path: Path, ocr: WindowsOcr) -> str:
    from pypdf import PdfReader
    reader = PdfReader(str(path), strict=False)
    parts: list[str] = []
    image_count = 0
    for page in reader.pages[:500]:
        text = page.extract_text() or ""
        if text.strip():
            parts.append(text)
        elif ocr.ready and image_count < 20:
            try:
                for image in page.images:
                    if image_count >= 20:
                        break
                    image_count += 1
                    recognized = ocr_image_bytes(ocr, image.data, Path(image.name).suffix)
                    if recognized.strip():
                        parts.append(recognized)
            except Exception:
                pass
        if sum(len(part) for part in parts) >= MAX_FILE_BYTES:
            break
    return "\n".join(parts)[:MAX_FILE_BYTES]


def extract_zip_text(path: Path, ocr: WindowsOcr | None = None) -> str:
    ext = path.suffix.casefold()
    text_parts: list[str] = []
    total = 0
    with zipfile.ZipFile(path) as archive:
        infos = []
        for info in archive.infolist():
            name = info.filename.casefold()
            if ext == ".zip":
                if Path(name).suffix in TEXT_EXTENSIONS and info.file_size <= MAX_FILE_BYTES:
                    infos.append(info)
                continue
            if not name.endswith((".xml", ".xhtml", ".html", ".htm")):
                continue
            if ext in {".docx", ".docm"} and (name.startswith("word/document") or name.startswith("word/header") or name.startswith("word/footer") or name.startswith("word/footnotes")):
                infos.append(info)
            elif ext in {".pptx", ".pptm"} and (name.startswith("ppt/slides/slide") or name.startswith("ppt/notesSlides/notesSlide")):
                infos.append(info)
            elif ext in {".xlsx", ".xlsm"} and (name == "xl/sharedstrings.xml" or name.startswith("xl/worksheets/sheet")):
                infos.append(info)
            elif ext in {".odt", ".ods", ".odp"} and name == "content.xml":
                infos.append(info)
            elif ext == ".epub" and ("/text/" in name or name.startswith("oebps/") or name.startswith("epub/")):
                infos.append(info)
        if ext in {".xlsx", ".xlsm"}:
            infos.sort(key=lambda info: (info.filename.casefold() != "xl/sharedstrings.xml", info.filename.casefold()))
        shared_strings: list[str] = []
        for info in infos[:300]:
            if info.file_size > MAX_DOCUMENT_BYTES or total + info.file_size > MAX_DOCUMENT_BYTES:
                continue
            total += info.file_size
            try:
                raw = archive.read(info)
                if ext == ".zip":
                    text_parts.append(raw.decode("utf-8", errors="replace"))
                    continue
                root = ET.fromstring(raw)
            except (ET.ParseError, OSError, RuntimeError):
                continue
            if ext in {".xlsx", ".xlsm"} and info.filename.casefold() == "xl/sharedstrings.xml":
                shared_strings = ["".join(node.itertext()) for node in root if node.tag.endswith("}si")]
            elif ext in {".xlsx", ".xlsm"}:
                for cell in root.iter():
                    if not cell.tag.endswith("}c"):
                        continue
                    value = next((child.text for child in cell if child.tag.endswith("}v")), None)
                    if value is None:
                        continue
                    if cell.attrib.get("t") == "s":
                        try:
                            text_parts.append(shared_strings[int(value)])
                        except (ValueError, IndexError):
                            pass
                    else:
                        text_parts.append(value)
            else:
                text_parts.extend(t.strip() for t in root.itertext() if t and t.strip())
        if ocr and ocr.ready:
            image_count = 0
            for info in archive.infolist():
                suffix = Path(info.filename).suffix.casefold()
                if suffix not in OCR_EXTENSIONS or info.file_size > 5 * 1024 * 1024:
                    continue
                image_count += 1
                if image_count > 20:
                    break
                temp_path = None
                try:
                    with tempfile.NamedTemporaryFile(prefix="jarvis-image-", suffix=suffix, delete=False) as temp:
                        temp.write(archive.read(info))
                        temp_path = Path(temp.name)
                    text = ocr.recognize(temp_path)
                    if text.strip():
                        text_parts.append(text)
                except (OSError, RuntimeError, zipfile.BadZipFile):
                    pass
                finally:
                    if temp_path:
                        temp_path.unlink(missing_ok=True)
        return "\n".join(text_parts)[:MAX_FILE_BYTES]


class FileIndex:
    def __init__(self, roots: list[Path], database_path: Path | None = None):
        self.roots = list(dict.fromkeys(root.resolve(strict=True) for root in roots))
        if not self.roots or any(not root.is_dir() for root in self.roots):
            raise ValueError("Every search root must be an existing folder")
        self.lock = threading.RLock()
        default_db = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Jarvis" / "jarvis_index.sqlite3"
                      if getattr(sys, "frozen", False) else Path(__file__).with_name("jarvis_index.sqlite3"))
        self.database_path = Path(database_path or default_db)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.database_files = {str(self.database_path.resolve()), str(Path(str(self.database_path) + "-wal").resolve()), str(Path(str(self.database_path) + "-shm").resolve())}
        self.db = sqlite3.connect(str(self.database_path), check_same_thread=False, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, root TEXT NOT NULL,
            name TEXT NOT NULL, relative TEXT NOT NULL, size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL, content TEXT NOT NULL DEFAULT '', generation INTEGER NOT NULL DEFAULT 0,
            kind TEXT NOT NULL DEFAULT 'file'
        )""")
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(files)")}
        if "kind" not in columns:
            self.db.execute("ALTER TABLE files ADD COLUMN kind TEXT NOT NULL DEFAULT 'file'")
        self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(name, relative, content, content='files', content_rowid='id')")
        self.db.executescript("""
            CREATE TRIGGER IF NOT EXISTS files_ai AFTER INSERT ON files BEGIN
                INSERT INTO files_fts(rowid, name, relative, content) VALUES (new.id, new.name, new.relative, new.content);
            END;
            CREATE TRIGGER IF NOT EXISTS files_ad AFTER DELETE ON files BEGIN
                INSERT INTO files_fts(files_fts, rowid, name, relative, content) VALUES ('delete', old.id, old.name, old.relative, old.content);
            END;
            CREATE TRIGGER IF NOT EXISTS files_au AFTER UPDATE OF name, relative, content ON files
            WHEN old.name != new.name OR old.relative != new.relative OR old.content != new.content BEGIN
                INSERT INTO files_fts(files_fts, rowid, name, relative, content) VALUES ('delete', old.id, old.name, old.relative, old.content);
                INSERT INTO files_fts(rowid, name, relative, content) VALUES (new.id, new.name, new.relative, new.content);
            END;
        """)
        self.db.commit()
        self.indexed_at: str | None = None
        self.scanning = True
        self.scan_progress = 0
        self.directory_progress = 0
        self.scan_error_count = 0
        self.truncated = False
        self.error: str | None = None
        self.db.execute("""CREATE TABLE IF NOT EXISTS index_state (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), roots TEXT NOT NULL DEFAULT '',
            scanning INTEGER NOT NULL DEFAULT 0, files_scanned INTEGER NOT NULL DEFAULT 0,
            folders_scanned INTEGER NOT NULL DEFAULT 0, errors INTEGER NOT NULL DEFAULT 0,
            error_summary TEXT NOT NULL DEFAULT '', started_at TEXT NOT NULL DEFAULT '',
            completed_at TEXT NOT NULL DEFAULT '', heartbeat_at TEXT NOT NULL DEFAULT '')""")
        self.db.execute("INSERT OR IGNORE INTO index_state(singleton) VALUES (1)")
        self.db.commit()
        self.ocr = WindowsOcr()
        threading.Thread(target=self._run, daemon=True, name="jarvis-file-index").start()

    def _extract_content(self, path: Path) -> str:
        ext = path.suffix.casefold()
        try:
            if ext == ".pdf":
                return extract_pdf_text(path, self.ocr)
            if ext in TEXT_EXTENSIONS and path.stat().st_size <= MAX_FILE_BYTES:
                return path.read_text(encoding="utf-8", errors="replace")[:MAX_FILE_BYTES]
            if ext in DOCUMENT_EXTENSIONS and path.stat().st_size <= MAX_DOCUMENT_BYTES:
                return extract_zip_text(path, self.ocr)
            if ext in OCR_EXTENSIONS and path.stat().st_size <= MAX_IMAGE_BYTES:
                return self.ocr.recognize(path)
        except Exception:
            return ""
        return ""

    def _relative(self, path: Path) -> tuple[Path, str] | None:
        try:
            resolved = path.resolve()
            for root in self.roots:
                try:
                    rel = resolved.relative_to(root)
                    label = root.drive.rstrip("\\") if root == Path(root.anchor) else root.name
                    return root, f"{label}/{rel.as_posix()}"
                except ValueError:
                    continue
        except OSError:
            pass
        return None

    def _scan(self) -> None:
        with self.lock:
            self.scanning = True
            self.scan_progress = 0
            self.directory_progress = 0
            self.scan_error_count = 0
        generation = time.time_ns()
        visited_files = 0
        visited_folders = 0
        scan_errors = 0
        error_paths: list[str] = []
        home = Path.home()
        started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        roots_json = json.dumps([str(root) for root in self.roots], ensure_ascii=False)
        with self.lock:
            self.db.execute("""UPDATE index_state SET roots=?, scanning=1, files_scanned=0,
                folders_scanned=0, errors=0, error_summary='', started_at=?, heartbeat_at=? WHERE singleton=1""",
                (roots_json, started, started))
            self.db.commit()

        def record_error(path: object = "") -> None:
            nonlocal scan_errors
            scan_errors += 1
            label = str(path or "")
            if label and len(error_paths) < 8 and label not in error_paths:
                error_paths.append(label[:400])

        def record_entry(path: Path, kind: str, generation_id: int) -> None:
            nonlocal visited_files, visited_folders
            try:
                key = str(path.resolve())
                if key in self.database_files:
                    return
                relation = self._relative(path)
                if relation is None:
                    return
                owning_root, relative = relation
                stat = path.stat()
                size = stat.st_size if kind == "file" else 0
                with self.lock:
                    row = self.db.execute("SELECT size, mtime_ns, kind FROM files WHERE path=?", (key,)).fetchone()
                if row and row == (size, stat.st_mtime_ns, kind):
                    with self.lock:
                        self.db.execute("UPDATE files SET root=?, relative=?, generation=? WHERE path=?",
                                        (str(owning_root), relative, generation_id, key))
                else:
                    ext = path.suffix.casefold()
                    readable = (kind == "file" and (
                        (ext in TEXT_EXTENSIONS and size <= MAX_FILE_BYTES)
                        or (ext in DOCUMENT_EXTENSIONS and size <= MAX_DOCUMENT_BYTES)
                        or (ext in IMAGE_EXTENSIONS and size <= MAX_IMAGE_BYTES)))
                    content = self._extract_content(path) if readable else ""
                    with self.lock:
                        self.db.execute("""INSERT INTO files(path, root, name, relative, size, mtime_ns, content, generation, kind)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(path) DO UPDATE SET root=excluded.root, name=excluded.name, relative=excluded.relative,
                            size=excluded.size, mtime_ns=excluded.mtime_ns, content=excluded.content,
                            generation=excluded.generation, kind=excluded.kind""",
                            (key, str(owning_root), path.name, relative, size, stat.st_mtime_ns,
                             content.replace("\x00", " "), generation_id, kind))
                if kind == "file":
                    visited_files += 1
                else:
                    visited_folders += 1
                total = visited_files + visited_folders
                if total % 250 == 0:
                    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    with self.lock:
                        self.db.commit()
                        self.scan_progress = visited_files
                        self.directory_progress = visited_folders
                        self.scan_error_count = scan_errors
                        self.db.execute("""UPDATE index_state SET files_scanned=?, folders_scanned=?, errors=?,
                            error_summary=?, heartbeat_at=? WHERE singleton=1""",
                            (visited_files, visited_folders, scan_errors, "; ".join(error_paths), now))
                        self.db.commit()
            except (OSError, ValueError, sqlite3.Error) as exc:
                record_error(getattr(exc, "filename", "") or path)
        try:
            for root in self.roots:
                def walk_error(_exc):
                    record_error(getattr(_exc, "filename", "") or "")
                for current, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
                    dirs[:] = [d for d in dirs if d.casefold() not in SKIP_DIRS]
                    base = Path(current)
                    if base == root:
                        priority_order = {"program files (x86)": 0, "program files": 1,
                                          "steamlibrary": 2, "games": 3, "xboxgames": 4, "users": 5}
                    elif base.parent == root and base.name.casefold() == "users":
                        priority_order = {home.name.casefold(): 0, "public": 1}
                    elif base == home:
                        priority_order = {name: position for position, name in enumerate(
                            ("downloads", "desktop", "documents", "pictures", "videos", "onedrive"))}
                    elif base.name.casefold() in {"program files", "program files (x86)"}:
                        priority_order = {"steam": 0, "rockstar games": 1}
                    elif base.name.casefold() == "steam":
                        priority_order = {"steamapps": 0}
                    elif base.name.casefold() == "steamapps":
                        priority_order = {"common": 0}
                    elif base.name.casefold() == "common":
                        priority_order = {"red dead redemption 2": 0}
                    else:
                        priority_order = {}
                    dirs.sort(key=lambda name: (priority_order.get(name.casefold(), 100), name.casefold()))
                    for name in dirs:
                        record_entry(base / name, "folder", generation)
                    for name in files:
                        record_entry(base / name, "file", generation)
            with self.lock:
                self.db.commit()
                if not scan_errors:
                    self.db.execute("DELETE FROM files WHERE generation != ?", (generation,))
                    self.db.commit()
                completed = datetime.now(timezone.utc).isoformat(timespec="seconds")
                summary = "" if not error_paths else "; ".join(error_paths)
                self.scan_progress = visited_files
                self.directory_progress = visited_folders
                self.scan_error_count = scan_errors
                self.indexed_at = completed
                self.error = None if not scan_errors else f"{scan_errors:,} inaccessible or changing entries; examples: {summary}"
                self.db.execute("""UPDATE index_state SET roots=?, scanning=0, files_scanned=?, folders_scanned=?,
                    errors=?, error_summary=?, completed_at=?, heartbeat_at=? WHERE singleton=1""",
                    (roots_json, visited_files, visited_folders, scan_errors, summary, completed, completed))
                self.db.commit()
        except Exception as exc:
            with self.lock:
                self.error = f"Index scan stopped: {exc}"
                failed = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self.db.execute("UPDATE index_state SET scanning=0, errors=?, error_summary=?, heartbeat_at=? WHERE singleton=1",
                                (scan_errors + 1, str(exc)[:1000], failed))
                self.db.commit()
        finally:
            with self.lock:
                self.scanning = False

    def _run(self) -> None:
        while True:
            self._scan()
            time.sleep(RESCAN_SECONDS)

    def status(self) -> dict:
        with self.lock:
            file_count = self.db.execute("SELECT count(*) FROM files WHERE kind='file'").fetchone()[0]
            folder_count = self.db.execute("SELECT count(*) FROM files WHERE kind='folder'").fetchone()[0]
            return {"root": " · ".join(str(root) for root in self.roots), "file_count": file_count,
                "folder_count": folder_count, "error_count": self.scan_error_count,
                "version": 1, "indexed_at": self.indexed_at, "scanning": self.scanning,
                "scan_progress": self.scan_progress, "folder_progress": self.directory_progress,
                "truncated": False, "ocr_available": self.ocr.ready,
                "ocr_error": self.ocr.error, "error": self.error, "max_files": None}

    def search(self, query: str) -> list[dict]:
        with self.lock:
            return search_database(self.db, query)

    def close(self) -> None:
        self.ocr.close()
        with self.lock:
            self.db.close()

PAGE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Jarvis · Desktop prototype</title>
  <style>
    :root{color-scheme:dark;--bg:#0a0d12;--panel:#101720;--line:#202c39;--muted:#8e9dad;--text:#e9f0f7;--cyan:#78dce8;--green:#9ce6bd}
    *{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 85% -20%,#17303a 0,transparent 48%),var(--bg);color:var(--text);font:15px/1.5 Inter,Segoe UI,system-ui,sans-serif}
    main{max-width:1120px;margin:0 auto;padding:30px 24px 64px}.top{display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid var(--line);padding:0 0 20px}.brand{display:flex;align-items:center;gap:14px}.orb{width:42px;height:42px;border-radius:50%;border:1px solid #42858c;box-shadow:0 0 24px #43d5e333,inset 0 0 15px #43d5e322;display:grid;place-items:center;color:var(--cyan);font-size:21px}.eyebrow{font-size:11px;letter-spacing:.18em;text-transform:uppercase;color:var(--cyan)}h1{font-size:20px;margin:0;font-weight:600}.pill{font-size:12px;color:var(--green);border:1px solid #2d5845;border-radius:20px;padding:6px 11px}.intro{padding:36px 0 22px}.intro h2{font-size:30px;letter-spacing:-.03em;margin:0 0 8px}.intro p{color:var(--muted);margin:0;max-width:680px}.layout{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:20px;margin-top:22px}.card{background:linear-gradient(145deg,#131c26,#0e141c);border:1px solid var(--line);border-radius:14px;padding:20px}.chat{min-height:480px;display:flex;flex-direction:column}.label{font-size:11px;color:var(--muted);letter-spacing:.12em;text-transform:uppercase}.welcome{margin:25px 0 18px;padding:16px;border:1px solid #233541;border-radius:11px;background:#111d25}.welcome strong{color:var(--cyan);font-weight:600}.welcome p{margin:5px 0 0;color:#b9c6d2}.search{display:flex;gap:9px;margin-top:auto;padding-top:22px}.search input{flex:1;min-width:0;background:#0b1117;border:1px solid #2a3948;border-radius:9px;padding:13px 14px;color:var(--text);font:inherit;outline:none}.search input:focus{border-color:#4f9aa1;box-shadow:0 0 0 3px #48bec21a}button{cursor:pointer;border:0;border-radius:9px;padding:0 17px;background:#7fdce2;color:#061115;font:600 14px inherit}.hint{font-size:12px;color:var(--muted);margin:9px 2px}.results{margin-top:18px;display:grid;gap:10px}.result{border:1px solid var(--line);border-radius:10px;padding:13px 14px;background:#0c1219}.result-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}.result strong{font-size:14px;overflow-wrap:anywhere}.path{color:var(--cyan);font-size:12px;overflow-wrap:anywhere;margin-top:3px}.snippet{color:#acbac8;font-size:13px;margin-top:9px}.copy{border:1px solid #344454;background:transparent;color:#c9d5df;font-size:11px;padding:5px 8px;white-space:nowrap}.side h3{font-size:14px;margin:0 0 14px}.side .card+.card{margin-top:14px}.root{font-size:12px;color:#bfccd8;overflow-wrap:anywhere;margin-top:8px}.stat{font-size:22px;margin-top:8px}.small{font-size:12px;color:var(--muted)}.live{color:var(--green)}.notice{border-top:1px solid var(--line);margin-top:14px;padding-top:13px;color:#a4b1be;font-size:12px}.empty{padding:18px;text-align:center;color:var(--muted);border:1px dashed #31404e;border-radius:10px}.busy{color:var(--cyan)}
    .modes{display:flex;gap:7px;margin-top:24px;flex-wrap:wrap}.mode{border:1px solid #344454;background:transparent;color:#bdcbd7;padding:8px 12px;font:500 13px system-ui,sans-serif}.mode.active{border-color:#4b959b;background:#142a30;color:var(--cyan)}button{font:600 14px system-ui,sans-serif}.source{color:var(--cyan);font-size:12px}.risk{margin-top:8px;padding:10px;border-radius:8px;background:#161e27;font-size:12px}.risk.low{border:1px solid #2d5845}.risk.high{border:1px solid #713a3a;color:#ffb1b1}.risk.review,.risk.unknown{border:1px solid #66502c;color:#f0ce8a}\n    @media(max-width:760px){main{padding:18px 14px 40px}.layout{grid-template-columns:1fr}.side{display:grid;grid-template-columns:1fr 1fr;gap:12px}.side .card+.card{margin:0}.intro h2{font-size:25px}.top{align-items:flex-start}.pill{margin-top:7px}}
  </style>
</head>
<body><main>
  <header class="top"><div class="brand"><div class="orb">✳</div><div><div class="eyebrow">Personal computer assistant</div><h1>Jarvis · Prototype 03</h1></div></div><div class="pill" id="connection">Connecting…</div></header>
  <section class="intro"><h2>Good to have you here.</h2><p>Search your selected folder or mounted drives, ask the live web, and get current news. File downloads go to a quarantine folder for review.</p></section>
  <div class="layout"><section class="card chat"><div class="label">Your assistant</div><div class="welcome"><strong>Jarvis</strong><p>Tell me what you’re looking for. I’ll search filenames and readable file contents, then show the matching paths so you can open or copy them.</p></div><div class="modes" id="modes"><button type="button" class="mode active" data-mode="local">This PC</button><button type="button" class="mode" data-mode="web">Web / files</button><button type="button" class="mode" data-mode="news">News</button></div><div id="results" class="results"></div><form class="search" id="form"><input id="query" autocomplete="off" placeholder="Find a file or search its contents…" aria-label="Search files"><button type="submit">Search</button></form><div class="hint">Example: “Find the project notes about voice recognition”</div></section>
  <aside class="side"><section class="card"><div class="label">Computer scope</div><div class="root" id="root">Loading…</div><div class="notice">Accessible files and folder names are indexed across mounted drives, including installed apps and games. Content is extracted from supported documents, text files, archives, and images.</div></section><section class="card"><div class="label">Local index</div><div class="stat" id="count">—</div><div class="small">files indexed</div><div class="notice"><span class="live">● Live computer checks</span><div id="updated" class="small" style="margin-top:5px">Waiting for first scan…</div></div></section></aside></div>
</main><script>
const $=s=>document.querySelector(s), results=$('#results'); let mode='local';
function escapeHtml(s){return String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function safeUrl(s){try{const u=new URL(s);return ['http:','https:'].includes(u.protocol)?u.href:''}catch{return ''}}
async function status(){try{const r=await fetch('/api/status');const d=await r.json();$('#connection').textContent=d.error?'Index issue':d.scanning?('Indexing '+d.scan_progress.toLocaleString()+'…'):'Local · Ready';$('#root').textContent=d.root;$('#count').textContent=d.file_count.toLocaleString();const ocr=d.ocr_available?'Image OCR ready':('Image OCR unavailable'+(d.ocr_error?': '+d.ocr_error:''));$('#updated').textContent=ocr+(d.indexed_at?' · Updated '+new Date(d.indexed_at).toLocaleTimeString():' · Waiting for first scan…')+(d.error?' · '+d.error:'')}catch{$('#connection').textContent='Disconnected'}}
$('#modes').addEventListener('click',e=>{const b=e.target.closest('[data-mode]');if(!b)return;mode=b.dataset.mode;document.querySelectorAll('.mode').forEach(x=>x.classList.toggle('active',x===b));$('#query').placeholder=mode==='local'?'Find a file on this computer…':mode==='news'?'Ask about current news…':'Search the web for pages or files…'});
function renderWeb(d){if(d.error){results.innerHTML=`<div class="empty">${escapeHtml(d.error)}<br><span class="small">See README for provider setup.</span></div>`;return}if(!d.results?.length){results.innerHTML='<div class="empty">No results found.</div>';return}results.innerHTML=d.results.map(x=>{const url=safeUrl(x.url);return `<article class="result"><div class="result-head"><div><strong>${escapeHtml(x.title)}</strong><div class="path">${escapeHtml(x.published_date||new URL(url||'https://invalid.local').hostname)}</div></div>${url?`<button class="copy download" data-url="${escapeHtml(url)}">Download to quarantine</button>`:''}</div><div class="snippet">${escapeHtml(x.content)}</div>${url?`<div class="source"><a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">Open source ↗</a></div>`:''}</article>`}).join('');results.querySelectorAll('.download').forEach(b=>b.onclick=async()=>{b.disabled=true;b.textContent='Downloading…';try{const r=await fetch('/api/download',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:b.dataset.url})});const d=await r.json();if(!r.ok)throw Error(d.error||'Download failed');const cls=d.risk.toLowerCase();b.closest('.result').insertAdjacentHTML('beforeend',`<div class="risk ${cls}"><strong>Risk: ${escapeHtml(d.risk)}</strong> · ${escapeHtml(d.detail)}<br>Quarantined file: ${escapeHtml(d.file)}<br>SHA-256: ${escapeHtml(d.sha256)}<br><span class="small">Not opened or executed. Review before using.</span></div>`);b.textContent='Saved to quarantine'}catch(err){b.textContent='Try another link';alert(err.message)}finally{b.disabled=false}})}
$('#form').addEventListener('submit',async e=>{e.preventDefault();const q=$('#query').value.trim();if(!q)return;results.innerHTML='<div class="empty busy">Searching…</div>';try{if(mode==='local'){const r=await fetch('/api/search?q='+encodeURIComponent(q));const d=await r.json();if(!d.results.length){results.innerHTML='<div class="empty">No matches yet. Try fewer or more specific words.</div>';return}results.innerHTML=d.results.map(x=>`<article class="result"><div class="result-head"><div><strong>${escapeHtml(x.name)}</strong><div class="path">${escapeHtml(x.relative)}</div></div><button class="copy" data-path="${escapeHtml(x.path)}">Copy path</button></div><div class="snippet">${escapeHtml(x.snippet||'Filename match')}</div></article>`).join('');results.querySelectorAll('.copy').forEach(b=>b.onclick=async()=>{try{await navigator.clipboard.writeText(b.dataset.path);b.textContent='Copied'}catch{b.textContent='Select path'}})}else{const topic=mode==='news'?'news':'general';const r=await fetch('/api/web?q='+encodeURIComponent(q)+'&topic='+topic);renderWeb(await r.json())}}catch{results.innerHTML='<div class="empty">Could not reach the Jarvis service or search provider.</div>'}});
status();setInterval(status,2500);</script></body></html>"""


def handler_for(index: FileIndex):
    def check_public_https(url: str) -> tuple[str, str]:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Only direct HTTPS links are allowed for downloads")
        if parsed.port not in (None, 443):
            raise ValueError("Non-standard web ports are not allowed")
        host = parsed.hostname.encode("idna").decode("ascii")
        addresses = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        if not addresses or any(not ipaddress.ip_address(addr).is_global for addr in addresses):
            raise ValueError("The link does not resolve only to public internet addresses")
        return host, parsed.path.rsplit("/", 1)[-1]

    class PublicHTTPSRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            check_public_https(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    def web_search(query: str, topic: str) -> dict:
        api_key = os.environ.get("TAVILY_API_KEY")
        if not api_key:
            return {"error": "Online search needs a Tavily API key. Set TAVILY_API_KEY, then restart Jarvis."}
        if topic not in {"general", "news"}:
            topic = "general"
        payload = json.dumps({"query": query[:300], "topic": topic, "search_depth": "basic", "max_results": 8, "include_answer": False, "include_raw_content": False}).encode("utf-8")
        request = urllib.request.Request(
            "https://api.tavily.com/search", data=payload,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.loads(response.read(2_000_000))
        except urllib.error.HTTPError as exc:
            return {"error": f"Web search provider returned HTTP {exc.code}. Check the API key and quota."}
        except (OSError, ValueError, json.JSONDecodeError):
            return {"error": "Could not reach the web search provider."}
        results = []
        for item in data.get("results", []):
            results.append({"title": str(item.get("title", ""))[:300], "url": str(item.get("url", ""))[:2000], "content": str(item.get("content", ""))[:1200], "published_date": str(item.get("published_date", ""))[:100], "score": item.get("score")})
        return {"query": query, "topic": topic, "results": results}

    def vt_hash_report(sha256: str) -> dict:
        key = os.environ.get("VIRUSTOTAL_API_KEY")
        if not key:
            return {"risk": "Unknown", "detail": "No VirusTotal key configured; the file was not uploaded."}
        request = urllib.request.Request(
            f"https://www.virustotal.com/api/v3/files/{sha256}",
            headers={"x-apikey": key},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                data = json.loads(response.read(2_000_000))
            stats = data.get("data", {}).get("attributes", {}).get("last_analysis_stats", {})
            bad = int(stats.get("malicious", 0)) + int(stats.get("suspicious", 0))
            total = sum(int(value) for value in stats.values())
            if total == 0:
                return {"risk": "Unknown", "detail": "No completed analysis is available for this hash. The file was not uploaded."}
            return {"risk": "High" if bad else "Low", "detections": bad, "engines": total, "detail": f"{bad} of {total} engines marked this hash malicious or suspicious."}
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {"risk": "Unknown", "detail": "This hash has no VirusTotal report. The file was not uploaded."}
            return {"risk": "Unknown", "detail": f"VirusTotal lookup returned HTTP {exc.code}. The file was not uploaded."}
        except (OSError, ValueError, json.JSONDecodeError):
            return {"risk": "Unknown", "detail": "VirusTotal lookup failed. The file was not uploaded."}

    def download_file(url: str) -> dict:
        host, url_name = check_public_https(url)
        opener = urllib.request.build_opener(PublicHTTPSRedirect)
        request = urllib.request.Request(url, headers={"User-Agent": "JarvisPrototype/0.2"})
        with opener.open(request, timeout=30) as response:
            final_host, _ = check_public_https(response.geturl())
            content_type = response.headers.get_content_type()
            disposition = response.headers.get_filename()
            name = disposition or unquote(url_name) or "download.bin"
            name = Path(name.replace("\\", "/")).name
            name = re.sub(r"[^A-Za-z0-9._ ()-]", "_", name).strip(" .")[:150] or "download.bin"
            suffix = Path(name).suffix.casefold()
            if content_type in {"text/html", "application/xhtml+xml"} or suffix in {".html", ".htm"}:
                raise ValueError("This link is a web page, not a direct file download. Open the source and choose its direct file link.")
            length = response.headers.get("Content-Length")
            if length and int(length) > MAX_DOWNLOAD_BYTES:
                raise ValueError("Download exceeds the 100 MB prototype limit")
            chunks, total = [], 0
            while True:
                block = response.read(64 * 1024)
                if not block:
                    break
                total += len(block)
                if total > MAX_DOWNLOAD_BYTES:
                    raise ValueError("Download exceeds the 100 MB prototype limit")
                chunks.append(block)
        if total == 0:
            raise ValueError("The server returned an empty file")
        destination = Path.home() / "Downloads" / "Jarvis-Quarantine"
        destination.mkdir(parents=True, exist_ok=True)
        final_path = destination / name
        if final_path.exists():
            final_path = destination / f"{final_path.stem}-{int(time.time())}{final_path.suffix}"
        content = b"".join(chunks)
        digest = hashlib.sha256(content).hexdigest()
        # Write a newly named file exclusively; never overwrite an existing file.
        with final_path.open("xb") as output:
            output.write(content)
        report = vt_hash_report(digest)
        suffix = final_path.suffix.casefold()
        if report["risk"] == "Unknown" and suffix in {".exe", ".msi", ".bat", ".cmd", ".ps1", ".scr", ".dll"}:
            report["risk"] = "Review"
            report["detail"] += " Executable/script type: treat as untrusted."
        return {"file": str(final_path), "sha256": digest, "bytes": total, "content_type": content_type, "source_host": final_host or host, **report}

    class Handler(BaseHTTPRequestHandler):
        server_version = "JarvisPrototype/0.1"

        def do_GET(self):  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/":
                body = PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path in {"/api/status", "/api/search", "/api/web"}:
                if parsed.path == "/api/status":
                    data = index.status()
                else:
                    query = parse_qs(parsed.query).get("q", [""])[0][:300]
                    if parsed.path == "/api/search":
                        data = {"query": query, "results": index.search(query)}
                    else:
                        topic = parse_qs(parsed.query).get("topic", ["general"])[0]
                        data = web_search(query, topic)
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def do_POST(self):  # noqa: N802
            if urlparse(self.path).path != "/api/download":
                self.send_error(404)
                return
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 10_000)
                payload = json.loads(self.rfile.read(length))
                result = download_file(str(payload.get("url", "")))
                body = json.dumps(result, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
            except (ValueError, OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
                body = json.dumps({"error": str(exc)[:500]}, ensure_ascii=False).encode("utf-8")
                self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    return Handler


def main() -> None:
    # Redirected Windows console streams may use cp1252. Backslash-replace keeps
    # diagnostics safe for filenames outside that code page; the JSON search
    # protocol below is ASCII-escaped and is decoded by the desktop client.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except (OSError, ValueError):
                pass
    parser = argparse.ArgumentParser(description="Run the local Jarvis file-search prototype")
    parser.add_argument("folder", nargs="?", help="folder Jarvis may search (default: current folder)")
    parser.add_argument("--all-drives", action="store_true", help="search all mounted local and removable Windows drives, including installed apps and games")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: localhost only)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--indexer", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--search-query", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.all_drives and args.folder:
        parser.error("Choose either a folder argument or --all-drives")
    if args.all_drives:
        if os.name != "nt":
            parser.error("--all-drives is available on Windows; pass a folder path on other systems")
        drive_mask = ctypes.windll.kernel32.GetLogicalDrives()
        roots = [Path(f"{letter}:\\") for i, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ") if drive_mask & (1 << i) and ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") in (2, 3)]
        if not roots:
            parser.error("No mounted drive roots were found")
    else:
        roots = [Path(args.folder or ".").expanduser()]
    if args.search_query is not None:
        database_path = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Jarvis" / "jarvis_index.sqlite3"
                         if getattr(sys, "frozen", False) else Path(__file__).with_name("jarvis_index.sqlite3"))
        output = {"results": [], "file_count": 0, "folder_count": 0, "scanning": False,
                  "scan_progress": 0, "folder_progress": 0, "error_count": 0, "error": None}
        if database_path.exists():
            try:
                db = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True, timeout=3)
                columns = {row[1] for row in db.execute("PRAGMA table_info(files)")}
                kind_expr = "kind" if "kind" in columns else "'file'"
                output["file_count"] = db.execute(f"SELECT count(*) FROM files WHERE {kind_expr}='file'").fetchone()[0]
                if "kind" in columns:
                    output["folder_count"] = db.execute("SELECT count(*) FROM files WHERE kind='folder'").fetchone()[0]
                try:
                    state = db.execute("""SELECT scanning, files_scanned, folders_scanned, errors,
                        error_summary, completed_at FROM index_state WHERE singleton=1""").fetchone()
                    if state:
                        (output["scanning"], output["scan_progress"], output["folder_progress"],
                         output["error_count"], output["error"], output["indexed_at"]) = state
                except sqlite3.Error:
                    pass
                output["results"] = search_database(db, args.search_query)
                db.close()
            except sqlite3.Error as exc:
                output["error"] = str(exc)
        print(json.dumps(output, ensure_ascii=True))
        return
    try:
        index = FileIndex(roots)
        if args.indexer:
            print(f"Jarvis indexing {len(index.roots)} root(s)", flush=True)
            while True:
                time.sleep(3600)
        server = ThreadingHTTPServer((args.host, args.port), handler_for(index))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Jarvis is serving locally at http://127.0.0.1:{args.port}")
    print(f"Search scope: {' · '.join(str(root) for root in index.roots)}")
    print("Read-only local search. Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Jarvis…")
    finally:
        server.server_close()
        index.close()


if __name__ == "__main__":
    main()
