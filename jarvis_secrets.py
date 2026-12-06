"""Windows DPAPI-backed secret storage for the Jarvis desktop prototype."""
from __future__ import annotations

import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(data: bytes, decrypt: bool) -> bytes:
    source_buffer = ctypes.create_string_buffer(data)
    source = DATA_BLOB(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = DATA_BLOB()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if decrypt:
        fn = crypt32.CryptUnprotectData
        fn.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(DATA_BLOB),
                       wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
        fn.restype = wintypes.BOOL
        ok = fn(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result))
    else:
        fn = crypt32.CryptProtectData
        fn.argtypes = [ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB),
                       wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
        fn.restype = wintypes.BOOL
        ok = fn(ctypes.byref(source), "Jarvis Claude API key", None, None, None, 0, ctypes.byref(result))
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel32.LocalFree.restype = wintypes.HLOCAL
        kernel32.LocalFree(result.pbData)


def key_path() -> Path:
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return appdata / "Jarvis" / "anthropic.key.dpapi"


def protect_local_data(value: bytes) -> bytes:
    return _crypt(value, decrypt=False)


def unprotect_local_data(value: bytes) -> bytes:
    return _crypt(value, decrypt=True)


def load_claude_config() -> dict[str, str]:
    defaults = {"api_key": "", "provider": "openai_compatible", "base_url": "http://localhost:11434/v1",
                "model": "llama3.2", "tavily_api_key": ""}
    try:
        raw = _crypt(key_path().read_bytes(), decrypt=True).decode("utf-8")
        try:
            config = json.loads(raw)
        except json.JSONDecodeError:
            # Backward compatibility with keys saved by the earlier setup tool.
            return {**defaults, "api_key": raw, "provider": "anthropic", "base_url": "https://api.anthropic.com", "model": "claude-sonnet-5"}
        defaults.update({k: str(config.get(k, v)) for k, v in defaults.items()})
        defaults.update({"provider": str(config.get("provider", "anthropic")),
                         "base_url": str(config.get("base_url", "https://api.anthropic.com")),
                         "model": str(config.get("model", "claude-sonnet-5"))})
        return defaults
    except FileNotFoundError:
        return defaults
    except (OSError, UnicodeError):
        return defaults


def load_claude_key() -> str:
    return load_claude_config()["api_key"]


def save_claude_config(api_key: str, provider: str, base_url: str, tavily_api_key: str = "", model: str = "") -> None:
    path = key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    bundle = json.dumps({"api_key": api_key, "provider": provider, "base_url": base_url,
                         "model": model, "tavily_api_key": tavily_api_key}, ensure_ascii=False)
    path.write_bytes(_crypt(bundle.encode("utf-8"), decrypt=False))


def save_claude_key(value: str) -> None:
    save_claude_config(value, "anthropic", "https://api.anthropic.com")
