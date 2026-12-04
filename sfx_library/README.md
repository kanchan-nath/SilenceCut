# SilenceCut Local SFX Library

Drop your royalty-free `.wav`, `.mp3`, `.m4a`, `.flac`, or `.ogg` sound effects into the category folders below:

- `whoosh/` — transitions, swishes, sweeps (automatically peak-aligned to cuts)
- `pop/` — text pop-ups, bullet reveals, UI highlights (start-aligned)
- `click/` — mouse clicks, keyboard taps, subtle accents (start-aligned)
- `riser/` — tension builds leading into a reveal or cut (peak-aligned)
- `hit/` — impact hits, booms, punchy emphasis (start-aligned)
- `ui/` — notifications, chimes, checkmarks, subtle tech sounds (start-aligned)
- `ambient/` — subtle room tone or soft pads (start-aligned)

## Recommended Free, YouTube-Safe Sources

1. **Blackmagic Fairlight Sound Library** — Free official download from Blackmagic (500+ foley, hits, ambiences).
2. **Mixkit Free Sound Effects** (`https://mixkit.co/free-sound-effects/`) — Free WAV downloads, commercial YouTube use allowed without attribution.
3. **YouTube Audio Library** — Built into YouTube Studio, safe for monetized videos.
4. **Pixabay Sound Effects / Freesound (CC0 filter only)** — Commercial use without attribution when filtered to CC0.

## How SilenceCut Processes These Files

When you run `POST /api/sfx/reindex` (or the first time you plan SFX):
- Leading and trailing dead air below `-45 dBFS` is automatically trimmed.
- Each file's loudest impact point (`peak_offset_ms`) is measured so whooshes and risers hit on the exact frame.
- Cleaned `48 kHz` stereo `.wav` files and `sfx_index.json` are cached in `sfx_library/.cache/` (gitignored).
- During a job, SFX are automatically leveled below your measured voiceover loudness (with extra attenuation when overlapping speech).
