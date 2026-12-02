# fluidvoice-omarchy

Omarchy-Plugin (Framework-Notebook, Arch/Omarchy von DHH), um **FluidVoice auf dem
M5 Ultra (Mac)** vom Notebook aus zu steuern – oben in der Omarchy-Top-Bar (Waybar,
neben Bildschirmaufnahme/Erinnerung/Nachtlicht) ein **FluidVoice-"F"-Symbol** wie auf
dem Mac. Klick öffnet die Steuerung, besonders das **eigene Wörterbuch** für falsch
erkannte Wörter. Veröffentlichung auf GitHub + offiziell als Omarchy-Plugin.

## Machbarkeit (Firstmate-Read-only-Check 2026-12-02)

- FluidVoice.app läuft auf dem Mac (PID 657), Helper `fluid-intelligence-mlx
  serve-json --backend fluiddecode` (PID 3650).
- **FluidVoice lauscht auf TCP `*:47733`** (alle Interfaces → vom Notebook über
  Netz/Tailscale erreichbar). Kandidat für die Steuer-API.
- Wörterbuch-Dateien unter `~/Library/Application Support/FluidVoice/`:
  - `parakeet_custom_vocabulary.json` (eigenes Vokabular / falsch erkannte Wörter)
  - `pronunciation-dictionary-v1.json` (Aussprache-Wörterbuch)
  - dazu `TranscriptionHistory.sqlite3`, `Meetings/`, `MeetingModels/`.

## Offene Untersuchung (Scout)

- FluidVoice-API auf :47733 kartieren (Endpunkte, Steuer- + Wörterbuch-Operationen,
  Auth, read-only sondieren).
- Wörterbuch-Struktur + wie FluidVoice sie liest/aktualisiert (Remote-Edit möglich?).
- Omarchy-Plugin-Mechanismus (Waybar-Custom-Module, omarchy-menu, offizieller
  Plugin-Pfad) + Cross-Device-Brücke Notebook→Mac.
- Design-Vorschlag + Veröffentlichungspfad GitHub + Omarchy offiziell.

Abgrenzung: private Rohdaten (Transkripte, Wörterbuch-Inhalte) nie in Git/Cloud;
das Plugin überträgt nur Steuerbefehle/Wörterbuch-Edits im Auftrag des Captains.