#!/usr/bin/env python3
"""Organize raw SFX downloads into SilenceCut/sfx_library/ and build sfx_index.json.

Uses only Python stdlib + FFmpeg/FFprobe so it runs anywhere on macOS.
"""

from __future__ import annotations

import array
import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

SOURCE_DIR = Path("/Users/kanchannath/Downloads/SFX Sound Effects")
REPO_ROOT = Path(__file__).resolve().parents[1]
LIBRARY_DIR = REPO_ROOT / "sfx_library"
CACHE_DIR = LIBRARY_DIR / ".cache"
INDEX_FILE = CACHE_DIR / "sfx_index.json"
CATALOG_MD = LIBRARY_DIR / "CATALOG.md"

FFMPEG = "/opt/homebrew/bin/ffmpeg"
FFPROBE = "/opt/homebrew/bin/ffprobe"

AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aif", ".aiff"}
VALID_CATEGORIES = ("whoosh", "pop", "click", "riser", "hit", "ui", "ambient")

CATEGORY_SYNC_MODE = {
    "click": "start",
    "pop": "start",
    "ui": "start",
    "whoosh": "peak",
    "riser": "peak",
    "hit": "start",
    "ambient": "start",
}

# Skip compilation videos that contain dozens of mixed SFX
SKIP_FILES = {
    "all type of sound in this video.mp4",
}

# Extract audio from single-SFX .mp4 files
EXTRACT_MP4_FILES = {
    "gears_turning_sound_effect_free_fwost38lbfe_137.mp4": ("click", "mech_gears_turning"),
}


def probe_duration_sec(path: Path) -> float:
    cmd = [
        FFPROBE,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    try:
        return max(0.0, float(proc.stdout.strip()))
    except ValueError:
        return 0.0


def clean_slug(stem: str) -> str:
    s = stem.lower()
    # Remove common YouTube/download boilerplate
    for junk in (
        r"\bonlymp3\.to\s*-\s*",
        r"\bsound\s*effects?\b",
        r"\bsound\s*effect\b",
        r"\bsound\s*fx\b",
        r"\bno\s*copyright\b",
        r"\bfree\s*(?:music\s*)?to\s*use\b",
        r"\bfree\s*use\b",
        r"\bsfx\s*producer\b",
        r"\(mp3_160k\)",
        r"\(256kbps\s*cbr\)",
        r"\(hd\)",
        r"\(most\s*viewed\s*video\)",
        r"\bby\s*90\s*creators\b",
        r"-\d{2,3}k-\d{10,}",
        r"-0lhhruuw2n8.*",
        r"-h9cwqam\w+",
    ):
        s = re.sub(junk, " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\.wav$", "", s)
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    s = re.sub(r"_+", "_", s)
    return s or "sfx"


def classify_sound(filename: str, duration_sec: float) -> tuple[str, str, list[str]]:
    """Return (category, clean_dest_stem, semantic_tags)."""
    low = filename.lower()
    slug = clean_slug(Path(filename).stem)

    # 1. Long tracks (> 15s) belong in ambient / background beds
    if duration_sec > 15.0:
        if any(k in low for k in ("podcast", "driving-ambition", "eyes-in-the-puddle", "purple-js", "trap-", "we-own-the-night", "zay-zay", "mixkit-21-445")):
            return "ambient", f"bgm_{slug}", ["ambient", "bgm", "music", "background"]
        return "ambient", f"ambience_{slug}", ["ambient", "atmosphere", "background"]

    # 2. Whoosh / Transition / Swish / Rewind / Fast-Forward
    if any(
        k in low
        for k in (
            "whoosh",
            "woosh",
            "swoosh",
            "swish",
            "swipe",
            "transition",
            "swing",
            "portal hop",
            "rewind",
            "fast forward",
            "zoom",
            "warping",
            "arrow",
            "lens flare",
        )
    ):
        tags = ["whoosh", "transition", "cut"]
        if any(k in low for k in ("fast", "short", "clean", "29 swing", "arrow", "swipe")):
            tags.append("fast")
        if any(k in low for k in ("long", "wind", "fire", "metal", "cinematic")):
            tags.append("cinematic")
        if "rewind" in low or "fast forward" in low:
            tags.append("tape")
        return "whoosh", f"transition_{slug}", list(dict.fromkeys(tags))

    # 3. Risers / Build-ups / Suspense / Power-ups
    if any(
        k in low
        for k in (
            "riser",
            "ascending",
            "build-up",
            "woosh-building",
            "swell",
            "drum roll",
            "suspense",
            "power-up",
            "light energy",
            "beating",
        )
    ):
        return "riser", f"riser_{slug}", ["riser", "buildup", "tension", "reveal"]

    # 4. Pops / Bubbles / Bloops / Cork
    if any(k in low for k in ("pop", "bloop", "cork")):
        return "pop", f"pop_{slug}", ["pop", "highlight", "text", "bubble", "subtle"]

    # 5. Clicks / Keyboard / Typewriter / Camera Shutter / Paper / Writing
    if any(
        k in low
        for k in (
            "click",
            "mouse",
            "keyboard",
            "typewriter",
            "shutter",
            "camera",
            "writing",
            "pencil",
            "paper",
            "crumpled",
        )
    ):
        sub = "click"
        tags = ["click", "subtle"]
        if "shutter" in low or "camera" in low:
            sub = "camera"
            tags.extend(["camera", "shutter", "photo", "snapshot"])
        elif "keyboard" in low or "typewriter" in low:
            sub = "type"
            tags.extend(["keyboard", "typing", "code", "terminal"])
        elif "paper" in low or "writing" in low or "pencil" in low or "crumpled" in low:
            sub = "paper"
            tags.extend(["paper", "writing", "notes", "script"])
        else:
            tags.extend(["mouse", "button", "ui"])
        return "click", f"{sub}_{slug}", list(dict.fromkeys(tags))

    # 6. Hits / Booms / Impacts / Drops / Slams / Crashes
    if any(
        k in low
        for k in (
            "boom",
            "hit",
            "impact",
            "drop",
            "slam",
            "crash",
            "subsonic",
            "struck",
            "punch",
            "shatter",
            "thud",
            "02 deep",
            "11 low quick",
            "hurt",
            "splat",
        )
    ):
        tags = ["hit", "impact", "emphasis"]
        if any(k in low for k in ("boom", "subsonic", "deep", "drop", "universe", "grand")):
            tags.extend(["boom", "cinematic", "bass"])
        if "glass" in low or "shatter" in low:
            tags.append("glass")
        return "hit", f"impact_{slug}", list(dict.fromkeys(tags))

    # 7. UI / Tech / Notifications / Alerts / Money / Clocks / Glitches / Correct / Error
    if any(
        k in low
        for k in (
            "notification",
            "iphone",
            "apple",
            "discord",
            "message",
            "menu",
            "select",
            "coin",
            "cash",
            "kaching",
            "ding",
            "correct",
            "win",
            "good-idea",
            "wrong",
            "error",
            "censor",
            "access",
            "processing",
            "dial-up",
            "switcher",
            "erased",
            "reboot",
            "data",
            "intermodulation",
            "restart",
            "disc",
            "network",
            "disconnect",
            "glitch",
            "download",
            "sci fi",
            "scifi",
            "digits",
            "hacking",
            "clock",
            "bell",
        )
    ):
        tags = ["ui", "tech"]
        if any(k in low for k in ("cash", "coin", "kaching")):
            prefix = "money"
            tags.extend(["money", "cash", "revenue", "price"])
        elif any(k in low for k in ("error", "wrong", "denied", "failure", "censor", "disconnect")):
            prefix = "alert"
            tags.extend(["error", "warning", "alert", "wrong"])
        elif any(k in low for k in ("correct", "win", "granted", "good-idea", "ding")):
            prefix = "success"
            tags.extend(["success", "correct", "win", "idea"])
        elif any(k in low for k in ("glitch", "hacking", "terminal", "data", "network", "processing", "download", "digits", "dial-up", "sci")):
            prefix = "tech"
            tags.extend(["terminal", "code", "glitch", "data"])
        elif "clock" in low:
            prefix = "timer"
            tags.extend(["clock", "timer", "countdown"])
        else:
            prefix = "notify"
            tags.extend(["notification", "popup", "message"])
        return "ui", f"{prefix}_{slug}", list(dict.fromkeys(tags))

    # 8. Comedy / Reactions / Misc & unnamed numbered packs (001..010, SOUND 1..10)
    if any(k in low for k in ("fart", "whistle", "barking", "goofy", "yeyy", "awww", "hmmm", "applause", "shocked", "party horn", "blows")):
        return "ui", f"reaction_{slug}", ["ui", "reaction", "comedy", "meme"]

    if any(k in low for k in ("spooky", "pulses", "racks", "bike wheel", "projector")):
        return "ambient", f"texture_{slug}", ["ambient", "texture", "foley"]

    # Unnamed numbered sounds (001.wav..010.wav, SOUND 1.mp3..10.mp3): route by duration
    if duration_sec <= 0.65:
        return "pop", f"short_{slug}", ["pop", "short", "subtle"]
    if duration_sec <= 2.2:
        return "whoosh", f"fx_{slug}", ["whoosh", "transition"]
    return "hit", f"fx_{slug}", ["hit", "cinematic"]


def _linear_to_dbfs(value: float, floor_db: float = -90.0) -> float:
    if value <= 1e-9:
        return floor_db
    return max(floor_db, 20.0 * math.log10(value))


def analyze_wav_16k(wav_path: Path, sync_mode: str) -> tuple[int, int, int, int, float, float]:
    """Return (trim_start_ms, trim_end_ms, duration_ms, peak_offset_ms, rms_dbfs, peak_dbfs)."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    pcm_i16 = array.array("h")
    pcm_i16.frombytes(raw)
    total = len(pcm_i16)
    if total == 0 or sr <= 0:
        return 0, 0, 0, 0, -90.0, -90.0

    samples = [s / 32768.0 for s in pcm_i16]
    threshold_lin = 10.0 ** (-45.0 / 20.0)
    env_win = max(1, int(round(sr * 0.005)))

    active_first = None
    active_last = None
    n_blocks = math.ceil(total / env_win)
    for b in range(n_blocks):
        s_idx = b * env_win
        e_idx = min(total, s_idx + env_win)
        pk = max(abs(samples[i]) for i in range(s_idx, e_idx))
        if pk >= threshold_lin:
            if active_first is None:
                active_first = b
            active_last = b

    if active_first is None or active_last is None:
        dur_ms = int(round((total / sr) * 1000.0))
        return 0, dur_ms, dur_ms, 0, -90.0, -90.0

    lead_samples = int(round(0.010 * sr))
    tail_samples = int(round(0.020 * sr))
    start_s = max(0, active_first * env_win - lead_samples)
    end_s = min(total, (active_last + 1) * env_win + tail_samples)

    trimmed = samples[start_s:end_s]
    trim_start_ms = int(round((start_s / sr) * 1000.0))
    trim_end_ms = int(round((end_s / sr) * 1000.0))
    dur_ms = max(1, trim_end_ms - trim_start_ms)

    sq_sum = sum(x * x for x in trimmed)
    rms = math.sqrt(sq_sum / max(1, len(trimmed)))
    peak = max(abs(x) for x in trimmed)
    rms_dbfs = round(_linear_to_dbfs(rms), 2)
    peak_dbfs = round(_linear_to_dbfs(peak), 2)

    if sync_mode == "start" or not trimmed:
        peak_offset_ms = 0
    else:
        rms_win = max(1, int(round(0.020 * sr)))
        hop = max(1, rms_win // 2)
        if len(trimmed) <= rms_win:
            peak_idx = max(range(len(trimmed)), key=lambda i: abs(trimmed[i]))
        else:
            best_energy = -1.0
            peak_idx = 0
            # Prefix sums for O(N) sliding window energy
            pref = [0.0] * (len(trimmed) + 1)
            for i, x in enumerate(trimmed):
                pref[i + 1] = pref[i] + x * x
            for pos in range(0, len(trimmed) - rms_win + 1, hop):
                energy = (pref[pos + rms_win] - pref[pos]) / rms_win
                if energy > best_energy:
                    best_energy = energy
                    peak_idx = pos + (rms_win // 2)
        peak_offset_ms = min(dur_ms, max(0, int(round((peak_idx / sr) * 1000.0))))

    return trim_start_ms, trim_end_ms, dur_ms, peak_offset_ms, rms_dbfs, peak_dbfs


def measure_lufs(wav_path: Path, fallback: float) -> float:
    cmd = [
        FFMPEG,
        "-hide_banner",
        "-nostats",
        "-i",
        str(wav_path),
        "-filter_complex",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    matches = re.findall(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
    if matches:
        try:
            val = float(matches[-1])
            if math.isfinite(val) and -70.0 < val < 0.0:
                return round(val, 2)
        except ValueError:
            pass
    return fallback


def main() -> None:
    if not SOURCE_DIR.is_dir():
        raise SystemExit(f"Source directory not found: {SOURCE_DIR}")

    for cat in VALID_CATEGORIES:
        (LIBRARY_DIR / cat).mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    used_names: dict[str, set[str]] = {cat: set() for cat in VALID_CATEGORIES}
    assets: list[dict] = []
    skipped: list[str] = []

    with tempfile.TemporaryDirectory(prefix="sfx_org_") as tmp:
        tmp_dir = Path(tmp)

        for src in sorted(SOURCE_DIR.iterdir()):
            if not src.is_file() or src.name.startswith("."):
                continue

            low_name = src.name.lower()
            if low_name in SKIP_FILES:
                skipped.append(f"{src.name} (compilation video)")
                continue

            if low_name in EXTRACT_MP4_FILES:
                cat, dest_stem = EXTRACT_MP4_FILES[low_name]
                tags = [cat, "gears", "mechanical", "foley"]
                dest_dir = LIBRARY_DIR / cat
                dest_path = dest_dir / f"{dest_stem}.wav"
                subprocess.run(
                    [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "2", "-ar", "48000", "-sample_fmt", "s16", str(dest_path)],
                    check=True,
                )
            elif src.suffix.lower() in AUDIO_EXTS:
                dur_sec = probe_duration_sec(src)
                cat, dest_stem, tags = classify_sound(src.name, dur_sec)
                dest_dir = LIBRARY_DIR / cat

                candidate = f"{dest_stem}{src.suffix.lower()}"
                counter = 2
                while candidate in used_names[cat]:
                    candidate = f"{dest_stem}_{counter}{src.suffix.lower()}"
                    counter += 1
                used_names[cat].add(candidate)

                dest_path = dest_dir / candidate
                shutil.copy2(src, dest_path)
            else:
                skipped.append(f"{src.name} (unsupported type)")
                continue

            # Build SilenceCut cache WAV + sfx_index.json entry
            rel_key = f"{cat}/{dest_path.name}"
            asset_id = hashlib.sha1(rel_key.encode("utf-8")).hexdigest()[:12]
            sync_mode = CATEGORY_SYNC_MODE[cat]

            probe_wav = tmp_dir / f"{asset_id}_16k.wav"
            subprocess.run(
                [
                    FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(dest_path), "-vn", "-ac", "1", "-ar", "16000",
                    "-sample_fmt", "s16", "-f", "wav", str(probe_wav),
                ],
                check=True,
            )

            trim_s, trim_e, dur_ms, peak_ms, rms_db, peak_db = analyze_wav_16k(probe_wav, sync_mode)
            cached_wav = CACHE_DIR / f"{cat}_{asset_id}.wav"
            subprocess.run(
                [
                    FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{max(0.0, trim_s / 1000.0):.6f}",
                    "-i", str(dest_path),
                    "-t", f"{max(0.02, dur_ms / 1000.0):.6f}",
                    "-vn", "-ac", "2", "-ar", "48000", "-sample_fmt", "s16",
                    "-f", "wav", str(cached_wav),
                ],
                check=True,
            )

            lufs = measure_lufs(cached_wav, fallback=rms_db)
            all_tags = list(dict.fromkeys(tags + [t for t in re.split(r"[^a-z0-9]+", dest_path.stem.lower()) if len(t) >= 2]))

            assets.append(
                {
                    "id": asset_id,
                    "name": dest_path.stem,
                    "category": cat,
                    "source_path": str(dest_path.resolve()),
                    "cached_wav_path": str(cached_wav.resolve()),
                    "sync_mode": sync_mode,
                    "duration_ms": dur_ms,
                    "trimmed_start_ms": trim_s,
                    "trimmed_end_ms": trim_e,
                    "peak_offset_ms": peak_ms,
                    "integrated_lufs": lufs,
                    "peak_dbfs": peak_db,
                    "tags": all_tags,
                }
            )

    payload = {
        "library_dir": str(LIBRARY_DIR.resolve()),
        "cache_dir": str(CACHE_DIR.resolve()),
        "assets": assets,
    }
    INDEX_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # Write human-friendly CATALOG.md cheat sheet
    by_cat: dict[str, list[dict]] = {cat: [] for cat in VALID_CATEGORIES}
    for a in assets:
        by_cat[a["category"]].append(a)

    lines = [
        "# SilenceCut Organized SFX Catalog",
        "",
        f"**Total Indexed Sounds:** {len(assets)} (auto-trimmed & peak-analyzed)",
        f"**Source Folder:** `{SOURCE_DIR}` (originals untouched)",
        "",
        "| Category | Count | Sync Mode | Best Used For |",
        "| --- | ---: | --- | --- |",
        f"| `whoosh` | {len(by_cat['whoosh'])} | `peak` | Scene cuts, B-roll transitions, zoom/rewind/fast-forward sweeps |",
        f"| `pop` | {len(by_cat['pop'])} | `start` | On-screen text pop-ups, bullet points, subtle word highlights |",
        f"| `click` | {len(by_cat['click'])} | `start` | Mouse clicks, keyboard typing, camera shutters, paper flips |",
        f"| `riser` | {len(by_cat['riser'])} | `peak` | Tension build-ups, swells, drum rolls leading into a reveal |",
        f"| `hit` | {len(by_cat['hit'])} | `start` | Punchy emphasis, big claims, warnings, bass drops, impacts |",
        f"| `ui` | {len(by_cat['ui'])} | `start` | Notifications, cash/coin, correct/error alerts, terminal glitches |",
        f"| `ambient` | {len(by_cat['ambient'])} | `start` | Background music beds & atmospheric textures (>15s) |",
        "",
    ]

    for cat in VALID_CATEGORIES:
        items = sorted(by_cat[cat], key=lambda x: x["name"])
        lines.append(f"## {cat}/ ({len(items)})")
        lines.append("")
        lines.append("| Name | Duration | Peak Offset | LUFS | Tags |")
        lines.append("| --- | ---: | ---: | ---: | --- |")
        for it in items:
            tags_str = ", ".join(it["tags"][:6])
            lines.append(
                f"| `{it['name']}` | {it['duration_ms']} ms | {it['peak_offset_ms']} ms | {it['integrated_lufs']} | {tags_str} |"
            )
        lines.append("")

    if skipped:
        lines.append("## Skipped")
        for s in skipped:
            lines.append(f"- {s}")

    CATALOG_MD.write_text("\n".join(lines), encoding="utf-8")

    print(f"DONE: organized={len(assets)} skipped={len(skipped)}")
    for cat in VALID_CATEGORIES:
        print(f"  {cat}: {len(by_cat[cat])}")


if __name__ == "__main__":
    main()
