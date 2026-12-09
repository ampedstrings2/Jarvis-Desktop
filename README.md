# J.A.R.V.I.S. Desktop

A Windows desktop assistant prototype with local file search, optional AI chat, live web/news search, encrypted local chat memory, reminders, YouTube upload checks, Gmail draft creation, and spoken replies. It has **no microphone input**. Voice replies use Windows speech synthesis and can be turned off in chat settings.

The interface keeps navigation and recent chats in a left sidebar, with the selected workspace on the right. The app and installer use the same dark navy and pale blue theme and a horizontally mirrored J mark; the printed J.A.R.V.I.S. name remains unchanged.

The project source is licensed under the [MIT License](LICENSE). The installer includes the license text. Third-party Python, Tcl/Tk, and other bundled runtime components retain their own licenses.

## Download and install

1. Download `Jarvis-Setup.exe` from the project's GitHub **Releases** page.
2. Run the installer. Jarvis installs for the current Windows account without administrator access. When updating an existing install, setup closes Jarvis from that install folder before replacing its executables; the separate local index, memory, and API settings remain in your Windows profile.
3. Launch **J.A.R.V.I.S. Desktop** from the Start menu.
4. Choose **AI / News keys** to set up an AI provider and optional Tavily web search key. A local Ollama model can run without a hosted API key.

The installer does not include API keys, your chat memory, or your file index. These are kept in your Windows user profile. Hosted AI and web search can incur provider charges; check each provider's free tier, limits, and terms.

## AI provider setup

Jarvis accepts three API protocols:

- **OpenAI-compatible Chat Completions:** OpenRouter, Groq, Together, compatible providers, and local Ollama. Enter the provider's base URL and exact model ID. The default local Ollama URL is `http://localhost:11434/v1`, with model `llama3.2`; leave the key empty for local Ollama. Other hosted compatible providers usually need a key.
- **Anthropic Messages API:** enter an Anthropic API key, `https://api.anthropic.com`, and a model ID enabled for your account

The API key is masked in the separate setup window and encrypted with Windows DPAPI for the current account. It is not stored in this repository. Remote endpoints must use HTTPS; HTTP is allowed only for loopback Ollama. The optional Tavily key enables Google-like web search and the separate live news briefing. You can chat with a local compatible model without any hosted key; live web search still needs a search provider key.

## Features and privacy

- **Chat:** type a message and press Enter or Send. Use **New chat** in the left sidebar or press **Ctrl+N** to start a clean conversation; replies that finish after switching chats stay with the conversation that started them. Choose **Fast**, **Balanced**, or **Thorough** AI speed. Fast uses shorter replies and lower reasoning effort; actual latency still depends on the selected model, provider, and network. Explicit requests to search, browse, Google, or look something up, along with current/news queries, use Tavily automatically. Local file/folder/device searches remain local. Saved AI and Tavily settings are reloaded before each chat or live-news watch.
- **Files:** the indexer searches file names, folder names, and paths across mounted fixed and removable drives, including installed applications and games. Windows permissions still apply; inaccessible paths are counted and reported, never bypassed. Text inside supported text files, PDFs, Office/OpenDocument files, ZIP archives, and OCR-supported images is indexed locally when within the configured size limits. Proprietary binary formats such as game asset bundles are located by name/path but are not decoded as document text. Local search results stay on this PC; excerpts are sent to your configured AI only when you opt in to sharing file snippets.
- **Memory:** conversations are stored in SQLite under `%LOCALAPPDATA%\Jarvis` and message contents are DPAPI-encrypted for the current Windows account. Use **Memory settings** in the sidebar to clear stored chat memory.
- **News and web:** Tavily performs web searches; the selected AI summarizes results. The Live Briefing panel is separate from chat and refreshes periodically while Jarvis is open.
- **Gmail:** Jarvis can open a prefilled Gmail compose draft. It never sends the message; review and send it yourself.
- **YouTube:** add public channel URLs or `@handles` in Schedule > YouTube Watchlist. New-upload checks run while Jarvis is open.
- **Reminders:** add exams or other events in Schedule. Alerts run while the app is open; overdue reminders appear when you reopen it.
- **Voice:** optional Windows voice output reads replies aloud. Choose the **J.A.R.V.I.S.**, **Natural**, or **Bright** profile and set speech pace to **Gentle**, **Natural**, or **Brisk**. The J.A.R.V.I.S. profile prefers an installed British English Windows voice and uses a restrained, slightly lower-pitched delivery; if one is unavailable, Windows uses its default voice. This is a speech-style preset, not a clone of a film actor's voice. Voice and pace choices are saved locally. There is no microphone control, recording, speech recognition, or audio upload.

Jarvis does not bypass file permissions, automatically execute downloads, or send email. The app's notifications and YouTube checks are not a Windows service and pause when Jarvis exits.

## Build from source (Windows)

Requirements: 64-bit Windows 10/11 and Python 3.10 or later. The build creates a self-contained per-user setup executable; end users do not need Python installed.

```powershell
py -m pip install -r requirements.txt
Set-ExecutionPolicy -Scope Process Bypass
.\build_windows.ps1
```

The build creates `release\Jarvis-Setup.exe` and the app folder `release\Jarvis\`. The installer is unsigned unless you configure a trusted signing certificate as described below. Publish only the installer and source, never your `%LOCALAPPDATA%\Jarvis` data or provider keys.

### Optional code signing

Install a valid public code-signing certificate with its private key in the current Windows account's Personal certificate store, then set `JARVIS_SIGNING_THUMBPRINT` to its thumbprint before running the build. The build signs and verifies the three bundled executables and the installer with SHA-256 and a timestamp. Never commit a `.pfx`, private key, or certificate password.

```powershell
$env:JARVIS_SIGNING_THUMBPRINT = "YOUR_CERTIFICATE_THUMBPRINT"
.\build_windows.ps1
```

Signing does **not** guarantee that SmartScreen warnings disappear on first download. Microsoft says new GitHub-distributed binaries can still prompt while publisher/file reputation builds; even EV signing no longer bypasses that. Microsoft Store distribution as MSIX is the documented route that avoids SmartScreen download warnings.

For source-only development, run:

```powershell
pyw .\desktop.pyw
```

## Current prototype limits

Live news, web search, and hosted AI require their respective services and accounts. Free tiers and model availability can change. File indexing can take time on large drives. Reminders and channel alerts require Jarvis to be running. The first release is an unsigned prototype and should be reviewed before broad public distribution.
