"""Secure setup for Anthropic, IBM Claude gateway, or OpenAI-compatible endpoints."""
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox, ttk
from jarvis_secrets import load_claude_config, save_claude_config
from jarvis_brand import draw_mirror_j

APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent

PROVIDERS = {
    "OpenAI-compatible (OpenRouter, Groq, Together, Ollama, etc.)": "openai_compatible",
    "Anthropic Messages API": "anthropic",
    "IBM iCA Claude Code gateway": "ibm_ica",
}
DEFAULTS = {
    "openai_compatible": ("http://localhost:11434/v1", "llama3.2"),
    "anthropic": ("https://api.anthropic.com", "claude-sonnet-5"),
    "ibm_ica": ("https://api.india.ica.ibm.com/ica", "claude-sonnet-5"),
}

def main():
    root = tk.Tk(); root.title("Jarvis - AI Connection"); root.geometry("620x520"); root.resizable(False, False)
    icon_path = APP_DIR / "jarvis.ico"
    if icon_path.is_file():
        try: root.iconbitmap(str(icon_path))
        except tk.TclError: pass
    root.configure(bg="#08172b")
    style = ttk.Style(root)
    try: style.theme_use("clam")
    except tk.TclError: pass
    style.configure("TFrame", background="#08172b")
    style.configure("TLabel", background="#08172b", foreground="#d7e8fa", font=("Segoe UI", 10))
    style.configure("Title.TLabel", background="#08172b", foreground="#d9edff", font=("Segoe UI", 15, "bold"))
    style.configure("TButton", background="#1a3557", foreground="#e8f3ff", padding=(10, 6))
    style.map("TButton", background=[("active", "#316fa8")])
    style.configure("TEntry", fieldbackground="#10243d", foreground="#e8f3ff", insertcolor="#d9edff")
    style.configure("TCombobox", fieldbackground="#10243d", background="#1a3557", foreground="#e8f3ff", arrowcolor="#a8d4ff")
    style.map("TCombobox", fieldbackground=[("readonly", "#10243d")], foreground=[("readonly", "#e8f3ff")])
    frame = ttk.Frame(root, padding=20); frame.pack(fill="both", expand=True)
    brand = ttk.Frame(frame); brand.pack(fill="x", pady=(0, 8))
    mark = tk.Canvas(brand, width=44, height=44, bg="#08172b", highlightthickness=0)
    draw_mirror_j(mark, 44, "#08172b"); mark.pack(side="left", padx=(0, 10))
    ttk.Label(brand, text="CHOOSE YOUR AI BRAIN", style="Title.TLabel").pack(side="left", anchor="center")
    ttk.Label(frame, text="Connect a compatible hosted provider or a local model. Keys are masked and encrypted for this Windows account.", wraplength=560).pack(anchor="w", pady=(8, 12))
    saved = load_claude_config(); provider = tk.StringVar(value=saved.get("provider", "openai_compatible"))
    ttk.Label(frame, text="API protocol / provider").pack(anchor="w")
    selector = ttk.Combobox(frame, state="readonly", values=list(PROVIDERS)); selector.pack(fill="x", pady=(0, 8))
    selector.set(next((label for label, key in PROVIDERS.items() if key == provider.get()), list(PROVIDERS)[0]))
    ttk.Label(frame, text="API base URL (include /v1 for OpenAI-compatible endpoints)").pack(anchor="w")
    base_url = tk.StringVar(value=saved.get("base_url", DEFAULTS[provider.get()][0])); ttk.Entry(frame, textvariable=base_url).pack(fill="x", pady=(0, 8))
    ttk.Label(frame, text="Model ID (from your provider)").pack(anchor="w")
    model = tk.StringVar(value=saved.get("model", DEFAULTS[provider.get()][1])); ttk.Entry(frame, textvariable=model).pack(fill="x", pady=(0, 8))
    ttk.Label(frame, text="API key (leave blank for local Ollama)").pack(anchor="w")
    key = tk.StringVar(); entry = ttk.Entry(frame, textvariable=key, show="*"); entry.pack(fill="x", pady=(0, 8)); entry.focus_set()
    ttk.Label(frame, text="Confirm API key (optional when unchanged or using a local model)").pack(anchor="w")
    confirm = tk.StringVar(); confirm_entry = ttk.Entry(frame, textvariable=confirm, show="*"); confirm_entry.pack(fill="x", pady=(0, 8))
    ttk.Label(frame, text="Tavily search key (optional; enables live web search and news)").pack(anchor="w")
    tavily = tk.StringVar(value=saved.get("tavily_api_key", "")); ttk.Entry(frame, textvariable=tavily, show="*").pack(fill="x", pady=(0, 10))
    def select_provider(_event=None):
        selected = PROVIDERS[selector.get()]
        old = provider.get()
        provider.set(selected)
        if not base_url.get().strip() or old != selected:
            base_url.set(DEFAULTS[selected][0]); model.set(DEFAULTS[selected][1])
        if old != selected:
            key.set(""); confirm.set("")
    selector.bind("<<ComboboxSelected>>", select_provider)
    def save():
        selected = PROVIDERS[selector.get()]; endpoint = base_url.get().strip().rstrip("/")
        entered_key = key.get().strip()
        value = entered_key if entered_key else (saved.get("api_key", "") if selected == saved.get("provider") else "")
        if not model.get().strip() or not endpoint:
            messagebox.showwarning("Jarvis", "Enter a base URL and model ID.", parent=root); return
        if selected != "openai_compatible" and not value:
            messagebox.showwarning("Jarvis", "This provider requires an API key.", parent=root); entry.focus_set(); return
        if entered_key and value != saved.get("api_key", "") and value != confirm.get().strip():
            messagebox.showwarning("Jarvis", "The API key entries do not match.", parent=root); confirm_entry.focus_set(); return
        local = endpoint.startswith(("http://localhost", "http://127.0.0.1", "http://[::1]"))
        if not endpoint.startswith("https://") and not (selected == "openai_compatible" and local):
            messagebox.showwarning("Jarvis", "Use HTTPS for remote providers. HTTP is allowed for local Ollama only.", parent=root); return
        try: save_claude_config(value, selected, endpoint, tavily.get().strip(), model.get().strip())
        except Exception as exc:
            messagebox.showerror("Jarvis", f"Could not save encrypted settings:\n{exc}", parent=root); return
        key.set(""); confirm.set(""); messagebox.showinfo("Jarvis", "AI connection saved encrypted. Jarvis reloads it the next time you chat or start live news.", parent=root); root.destroy()
    buttons = ttk.Frame(frame); buttons.pack(fill="x")
    ttk.Button(buttons, text="Cancel", command=root.destroy).pack(side="right")
    ttk.Button(buttons, text="Save securely", command=save).pack(side="right", padx=(0, 8))
    root.bind("<Return>", lambda _event: save()); root.mainloop()

if __name__ == "__main__": main()
