# J.A.R.V.I.S. Desktop v1.0.1

Maintenance update for the Windows desktop assistant.

## Highlights

- Native Windows app with a left chat-history sidebar and New Chat shortcut (`Ctrl+N`).
- Configurable AI response modes: Fast, Balanced, and Thorough.
- Optional Windows speech output with J.A.R.V.I.S., Natural, and Bright voice profiles, plus Gentle, Natural, and Brisk pacing.
- Local file and folder search, separate live-news briefing, reminders, YouTube channel checks, and unsent Gmail draft creation.
- Provider keys are configured by each user and protected for that Windows account. No user keys, chat memory, or local file index are included in this installer.

## Fixes in v1.0.1

- Broader recognition of explicit web-search requests such as “search for data about …” and “look up …”.
- Local PC, folder, and Downloads searches remain separate from web search.
- Saved AI and Tavily credentials are reloaded before chat and live-news searches, so newly saved settings take effect without restarting Jarvis.
- Chat status indicates when a web search is underway.

## Install

Download `Jarvis-Setup.exe` and run it on 64-bit Windows 10 or 11. The app installs for the current Windows account. See `README.md` for provider setup, privacy details, and current limitations.

## Notes

- This installer is unsigned and may trigger a Windows SmartScreen prompt.
- The J.A.R.V.I.S. speech profile uses a British English Windows voice when one is installed; otherwise it uses the system's default voice.
- AI and live web features require the user's own provider credentials. Hosted provider costs and limits depend on that provider.
- File search obeys Windows access permissions. Initial indexing may take time on large drives.

Verify the installer against `SHA256SUMS.txt` before installation.
