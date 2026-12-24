import os
import re
import sys
import json
import hashlib
import difflib
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

ASSETS_DIR = Path("assets")
BUILD_CACHE_DIR = Path(".build_cache")
CONFIG_FILE = Path("script_data.json")
OUTPUT_FILE = Path("final_shorts.mp4")
SUBS_FILE = Path("subtitles.ass")
VOICE_CACHE_HASH = ASSETS_DIR / "voice_cache.sha256"

EXPIRING_DEFAULT_ADAM_ID = "pNInz6obpgDQGcFmaJgB"

DEFAULT_SCRIPT_TEXT = (
    "In 1997, Honda built a 1.6-liter Civic that humiliated supercars without a turbo. "
    "The EK9 Civic Type R packed a hand-ported B16B engine screaming to 9,000 RPM and 185 horsepower, "
    "a seam-welded chassis, and a stripped interior with red Recaro seats. "
    "America never got it for 25 years, and now it's finally legal. Would you drive one?"
)

FPS = 30
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".jfif", ".bmp", ".avif"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}

ALLOWED_XFADE = {
    "fade",
    "fadeblack",
    "fadewhite",
    "wipeleft",
    "wiperight",
    "wipeup",
    "wipedown",
    "slideleft",
    "slideright",
    "slideup",
    "slidedown",
    "circleopen",
    "circleclose",
    "dissolve",
    "smoothleft",
    "smoothright",
    "distance",
}

DEFAULT_NUMBER_PATTERNS: list[tuple[tuple[str, ...], str]] = [
    (("nineteen", "ninety", "seven"), "1997"),
    (("nineteen", "ninety", "nine"), "1999"),
    (("nineteen", "ninety", "six"), "1996"),
    (("nineteen", "sixty", "four"), "1964"),
    (("nineteen", "eighty", "nine"), "1989"),
    (("two", "thousand", "two"), "2002"),
    (("twenty", "twenty", "six"), "2026"),
    (("twenty", "twenty", "seven"), "2027"),
    (("nine", "thousand"), "9000"),
    (("eight", "thousand"), "8000"),
    (("one", "hundred", "eighty", "five"), "185"),
    (("two", "hundred", "eighty"), "280"),
    (("one", "hundred", "forty"), "140"),
    (("three", "sixty"), "360"),
    (("eighty", "five"), "85"),
    (("thirty", "four"), "34"),
    (("thirty", "three"), "33"),
    (("thirty", "two"), "32"),
    (("thirty", "five"), "35"),
    (("twenty", "six"), "26"),
    (("twenty", "five"), "25"),
    (("e", "k", "nine"), "ek9"),
    (("ek", "nine"), "ek9"),
    (("b", "sixteen", "b"), "b16b"),
    (("one", "point", "six"), "16"),
    (("three", "point", "two"), "32"),
    (("r", "thirty", "four"), "r34"),
    (("r", "thirty", "three"), "r33"),
    (("r", "thirty", "two"), "r32"),
    (("r", "thirty", "five"), "r35"),
    (("s", "fifteen"), "s15"),
    (("s", "fourteen"), "s14"),
    (("s", "thirteen"), "s13"),
    (("six", "speed"), "6speed"),
    (("five", "speed"), "5speed"),
    (("mk", "four"), "mk4"),
    (("mk", "five"), "mk5"),
    (("four", "matic"), "4matic"),
    (("x", "drive"), "xdrive"),
    (("v", "twelve"), "v12"),
    (("v", "ten"), "v10"),
    (("v", "eight"), "v8"),
    (("v", "six"), "v6"),
    (("f", "one"), "f1"),
]


def load_config() -> dict:
    cfg = {
        "script_text": DEFAULT_SCRIPT_TEXT,
        "voice_speed": 1.15,
        "voice_delay": 0.18,
        "fade_dur": 0.0,
        "transition": "fade",
        "end_hold": 0.0,
        "sfx1_volume": 0.65,
        "sfx2_volume": 0.35,
        "bgm_volume": 0.0,
        "bgm_start": 0.0,
        "zoom_strength": 0.06,
        "number_map": {},
        "elevenlabs": {
            "enabled": False,
            "voice_id": EXPIRING_DEFAULT_ADAM_ID,
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {
                "stability": 0.50,
                "similarity_boost": 0.75,
            },
        },
        "scenes": [],
        "sfx_events": [],
        "listen_break": None,
        "poll": None,
        "audio": {},
        "safe_zone": {
            "margin_l": 80,
            "margin_r": 80,
            "sub_alignment": 5,
            "sub_margin_v": 0,
            "badge_margin_v": 305,
            "poll_y": 820,
        },
    }
    if CONFIG_FILE.exists():
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        for k, v in raw.items():
            if k in {"elevenlabs", "safe_zone", "audio"} and isinstance(v, dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
        print(f"Konfigürasyon yüklendi: {CONFIG_FILE}")
    else:
        print("script_data.json bulunamadı; varsayılan ayarlarla çalışılıyor.")
    return cfg


def clean_stem(p: Path, exts: set[str]) -> str:
    name = p.name.lower()
    changed = True
    while changed:
        changed = False
        for ext in exts:
            if name.endswith(ext):
                name = name[: -len(ext)]
                changed = True
    return name.strip()


def get_search_dirs() -> list[Path]:
    dirs = []
    if ASSETS_DIR.exists() and ASSETS_DIR.is_dir():
        dirs.append(ASSETS_DIR)
    dirs.append(Path("."))
    return dirs


def list_existing_assets() -> list[str]:
    if not ASSETS_DIR.exists() or not ASSETS_DIR.is_dir():
        return ["(assets klasörü yok)"]
    files = sorted(p.as_posix() for p in ASSETS_DIR.rglob("*") if p.is_file())
    return files if files else ["(assets klasörü boş)"]


def find_file_in_dirs(filename: str, allow_prefix: bool = True) -> Path | None:
    if not filename:
        return None
    cand = Path(filename)
    if cand.is_file():
        return cand

    valid_exts = IMAGE_EXTS | AUDIO_EXTS
    target_name = cand.name.lower().strip()
    target_stem = clean_stem(cand, valid_exts)

    for d in get_search_dirs():
        p = d / filename
        if p.is_file():
            return p
        if not d.exists() or not d.is_dir():
            continue
        candidates = (
            sorted(d.rglob("*")) if d == ASSETS_DIR else sorted(d.iterdir())
        )
        for f in candidates:
            if f.is_file() and f.name.lower().strip() == target_name:
                return f
        for f in candidates:
            if not f.is_file() or f.suffix.lower() not in valid_exts:
                continue
            if target_stem and clean_stem(f, valid_exts) == target_stem:
                return f
        if allow_prefix:
            for f in candidates:
                if not f.is_file() or f.suffix.lower() not in valid_exts:
                    continue
                if target_stem and clean_stem(f, valid_exts).startswith(target_stem):
                    return f
    return None


def find_audio(target_stem: str) -> Path | None:
    target = target_stem.lower()
    for d in get_search_dirs():
        if not d.exists() or not d.is_dir():
            continue
        candidates = (
            sorted(d.rglob("*")) if d == ASSETS_DIR else sorted(d.iterdir())
        )
        for f in candidates:
            if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                if clean_stem(f, AUDIO_EXTS) == target:
                    return f
    return None


def find_uploaded_elevenlabs_voice() -> Path | None:
    matches: list[Path] = []
    for d in get_search_dirs():
        if not d.exists() or not d.is_dir():
            continue
        candidates = (
            sorted(d.rglob("*")) if d == ASSETS_DIR else sorted(d.iterdir())
        )
        for f in candidates:
            if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                if f.name.lower().startswith("elevenlabs"):
                    matches.append(f)
    if matches:
        matches.sort(key=lambda p: p.name.lower())
        return matches[-1]
    return None


def list_ordered_sfx_candidates(
    voice_path: Path | None, bgm_path: Path | None
) -> list[Path]:
    excluded: set[Path] = set()
    for p in (voice_path, bgm_path):
        if p is not None:
            try:
                excluded.add(p.resolve())
            except OSError:
                excluded.add(p)

    pool: list[Path] = []
    for d in get_search_dirs():
        if not d.exists() or not d.is_dir():
            continue
        candidates = (
            sorted(d.rglob("*")) if d == ASSETS_DIR else sorted(d.iterdir())
        )
        for f in candidates:
            if not f.is_file() or f.suffix.lower() not in AUDIO_EXTS:
                continue
            try:
                rf = f.resolve()
            except OSError:
                rf = f
            if rf in excluded:
                continue
            low = f.name.lower()
            stem = clean_stem(f, AUDIO_EXTS)
            if low.startswith("elevenlabs") or stem in {"voice", "orta", "bgm"}:
                continue
            pool.append(f)
        if pool:
            break

    def sfx_sort_key(p: Path) -> tuple[int, int, str]:
        stem = clean_stem(p, AUDIO_EXTS)
        ts = re.search(r"(\d{10,14})$", stem)
        if ts:
            return (0, int(ts.group(1)), p.name.lower())
        m_sfx = re.match(r"^sfx[_\-\s]?(\d+)$", stem)
        if m_sfx:
            return (1, int(m_sfx.group(1)), p.name.lower())
        lead = re.match(r"^(\d+)", stem)
        if lead:
            return (2, int(lead.group(1)), p.name.lower())
        return (3, 0, p.name.lower())

    pool.sort(key=sfx_sort_key)
    return pool


def resolve_sfx_file(
    filename: str,
    ordered_sfx: list[Path],
    fallback_idx: int | None = None,
) -> Path | None:
    if not filename:
        return None
    direct = find_file_in_dirs(filename, allow_prefix=True)
    if direct:
        return direct

    stem = clean_stem(Path(filename), AUDIO_EXTS)
    m = re.match(r"^sfx[:_\-\s]?(\d+)$", stem)
    if m and ordered_sfx:
        slot = int(m.group(1)) - 1
        if 0 <= slot < len(ordered_sfx):
            chosen = ordered_sfx[slot]
            print(f"Otomatik SFX eşleşmesi: {filename} -> {chosen.name}")
            return chosen

    if fallback_idx is not None and 0 <= fallback_idx < len(ordered_sfx):
        chosen = ordered_sfx[fallback_idx]
        print(
            f"Otomatik SFX eşleşmesi (#{fallback_idx + 1}): "
            f"{filename} -> {chosen.name}"
        )
        return chosen
    return None


def find_bgm_file(voice_path: Path, cfg_audio: dict, bgm_vol: float) -> Path | None:
    if bgm_vol <= 0.0:
        return None
    if "bgm" in cfg_audio:
        bgm_name = cfg_audio.get("bgm")
        if not bgm_name:
            return None
        found = find_file_in_dirs(bgm_name)
        if found:
            return found
        print(f"UYARI: audio.bgm bulunamadı ({bgm_name}); BGM atlanıyor.")
        return None

    bgm = find_audio("bgm")
    if bgm:
        return bgm
    return None


def maybe_generate_voice(cfg: dict, script_text: str) -> Path | None:
    el = cfg.get("elevenlabs") or {}
    if not el.get("enabled"):
        return None

    api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        print(
            "ElevenLabs aktif ama ELEVENLABS_API_KEY bulunamadı; "
            "mevcut ses dosyası aranacak."
        )
        return None

    voice_id = (el.get("voice_id") or EXPIRING_DEFAULT_ADAM_ID).strip()
    model_id = el.get("model_id") or "eleven_multilingual_v2"
    voice_settings = el.get("voice_settings") or {
        "stability": 0.50,
        "similarity_boost": 0.75,
    }
    output_format = el.get("output_format") or "mp3_44100_128"

    payload = {
        "text": script_text,
        "model_id": model_id,
        "voice_settings": voice_settings,
    }
    hash_obj = {
        "voice_id": voice_id,
        "output_format": output_format,
        "payload": payload,
    }
    req_hash = hashlib.sha256(
        json.dumps(hash_obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    voice_out = ASSETS_DIR / "voice.mp3"

    if voice_out.exists() and VOICE_CACHE_HASH.exists():
        saved = VOICE_CACHE_HASH.read_text(encoding="utf-8").strip()
        if saved == req_hash:
            print("Cache eşleşti: ElevenLabs API çağrısı atlandı (0 kredi).")
            return voice_out

    url = (
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        f"?output_format={output_format}"
    )
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        method="POST",
    )

    print(
        f"ElevenLabs ses üretiliyor (model={model_id}, "
        f"{len(script_text)} karakter)..."
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            audio_bytes = resp.read()
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"ElevenLabs API hatası ({e.code}): {err_body[:400]}"
        ) from e

    tmp_path = ASSETS_DIR / "voice.mp3.tmp"
    tmp_path.write_bytes(audio_bytes)
    tmp_path.replace(voice_out)
    VOICE_CACHE_HASH.write_text(req_hash, encoding="utf-8")
    print(f"Ses kaydedildi ve önbelleğe alındı: {voice_out}")
    return voice_out


def resolve_voice_file(cfg: dict, script_text: str) -> Path:
    cfg_audio = cfg.get("audio") or {}

    if cfg_audio.get("voice"):
        explicit = find_file_in_dirs(cfg_audio["voice"])
        if explicit:
            return explicit
        print(f"UYARI: audio.voice bulunamadı ({cfg_audio['voice']}).")

    gen_voice = maybe_generate_voice(cfg, script_text)
    if gen_voice:
        return gen_voice

    uploaded_el = find_uploaded_elevenlabs_voice()
    if uploaded_el:
        return uploaded_el

    fallback = find_audio("voice") or find_audio("orta")
    if fallback:
        return fallback

    raise FileNotFoundError(
        "Seslendirme dosyası bulunamadı (ElevenLabs_*.mp3 / voice.mp3 / orta.mp3)! "
        f"Mevcut dosyalar: {list_existing_assets()}"
    )


def find_sfx_files(cfg_audio: dict) -> tuple[Path | None, Path | None]:
    sfx1 = None
    sfx2 = None

    if "sfx1" in cfg_audio:
        if cfg_audio["sfx1"]:
            sfx1 = find_file_in_dirs(cfg_audio["sfx1"])
            if not sfx1:
                print(f"UYARI: audio.sfx1 bulunamadı ({cfg_audio['sfx1']}).")
    else:
        sfx1 = find_audio("sfx1")

    if "sfx2" in cfg_audio:
        if cfg_audio["sfx2"]:
            sfx2 = find_file_in_dirs(cfg_audio["sfx2"])
            if not sfx2:
                print(f"UYARI: audio.sfx2 bulunamadı ({cfg_audio['sfx2']}).")
    else:
        sfx2 = find_audio("sfx2")

    return sfx1, sfx2


def resolve_sfx_events(
    cfg_events: list[dict],
    scene_starts: list[float],
    total_video_dur: float,
    ordered_sfx: list[Path],
) -> list[dict]:
    resolved: list[dict] = []
    n_scenes = len(scene_starts)

    for idx, ev in enumerate(cfg_events):
        fname = ev.get("file")
        if not fname:
            continue
        path = resolve_sfx_file(fname, ordered_sfx, fallback_idx=idx)
        if not path:
            print(f"UYARI: sfx_events[{idx}] bulunamadı ({fname}); atlanıyor.")
            continue

        at_raw = ev.get("at", 0.0)
        offset = float(ev.get("offset", 0.0))
        if isinstance(at_raw, (int, float)):
            start_t = float(at_raw)
        else:
            at_str = str(at_raw).strip().lower()
            if at_str == "start":
                start_t = 0.0
            elif at_str == "end":
                max_d = float(ev.get("max_dur", 2.0))
                start_t = max(0.0, total_video_dur - max_d)
            elif at_str.startswith("scene:"):
                s_idx = int(at_str.split(":", 1)[1])
                s_idx = max(0, min(n_scenes - 1, s_idx))
                start_t = scene_starts[s_idx]
            else:
                try:
                    start_t = float(at_str)
                except ValueError:
                    start_t = 0.0

        start_t = max(0.0, min(total_video_dur - 0.15, start_t + offset))
        raw_dur = get_audio_duration(path)
        max_dur = float(ev.get("max_dur", raw_dur))
        dur = max(0.1, min(raw_dur, max_dur, total_video_dur - start_t))
        fade_out = float(ev.get("fade_out", min(0.35, dur * 0.35)))
        vol = max(0.0, float(ev.get("volume", 0.45)))

        resolved.append({
            "path": path,
            "start": start_t,
            "dur": dur,
            "fade_out": max(0.03, min(dur * 0.8, fade_out)),
            "volume": vol,
        })

    return resolved


def image_sort_key(p: Path) -> tuple[int, str]:
    stem = clean_stem(p, IMAGE_EXTS)
    paren = re.search(r"\((\d+)\)$", stem)
    if paren:
        return (int(paren.group(1)), p.name.lower())
    lead = re.match(r"^(\d+)", stem)
    if lead:
        return (int(lead.group(1)), p.name.lower())
    trail = re.search(r"(\d+)$", stem)
    if trail:
        val = int(trail.group(1))
        if val < 1000:
            return (val, p.name.lower())
    return (0, p.name.lower())


def find_numbered_images() -> list[Path]:
    for d in get_search_dirs():
        if not d.exists() or not d.is_dir():
            continue
        all_files = sorted(d.iterdir())
        images = [
            f for f in all_files
            if f.is_file() and f.suffix.lower() in IMAGE_EXTS
        ]
        if images:
            images.sort(key=image_sort_key)
            return images
    raise FileNotFoundError(
        "assets/ klasöründe hiç görsel bulunamadı! "
        f"Mevcut dosyalar: {list_existing_assets()}"
    )


def build_collage_image(paths: list[Path], out_path: Path) -> Path:
    if len(paths) < 2 or len(paths) > 4:
        raise ValueError("Kolaj sahnesi 2–4 fotoğraf alabilir.")
    BUILD_CACHE_DIR.mkdir(parents=True, exist_ok=True)

    k = len(paths)
    band_h = 3840 // k
    cmd = ["ffmpeg", "-y"]
    for p in paths:
        cmd += ["-i", str(p)]

    f_parts = []
    labels = []
    for i in range(k):
        h = band_h if i < k - 1 else (3840 - band_h * (k - 1))
        f_parts.append(
            f"[{i}:v]scale=2160:{h}:force_original_aspect_ratio=increase,"
            f"crop=2160:{h},setsar=1,format=rgb24[c{i}]"
        )
        labels.append(f"[c{i}]")

    dividers = "".join(
        f",drawbox=x=0:y={band_h * j - 4}:w=2160:h=8:"
        "color=black@0.95:t=fill"
        for j in range(1, k)
    )
    f_parts.append(f"{''.join(labels)}vstack=inputs={k}{dividers}[out]")

    cmd += [
        "-filter_complex", ";".join(f_parts),
        "-map", "[out]",
        "-frames:v", "1",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)
    return out_path


def resolve_scenes(cfg: dict) -> list[dict]:
    cfg_scenes = cfg.get("scenes") or []
    default_tr = cfg.get("transition") or "fade"
    auto_images = find_numbered_images()

    if not cfg_scenes:
        print("Kullanılacak fotoğraflar:", [img.name for img in auto_images])
        return [
            {
                "path": img,
                "weight": 1.0,
                "motion": None,
                "badge": None,
                "transition": default_tr,
            }
            for img in auto_images
        ]

    resolved = []
    auto_cursor = 0
    for idx, item in enumerate(cfg_scenes):
        if item.get("collage"):
            c_paths = []
            for cname in item["collage"]:
                found = find_file_in_dirs(cname, allow_prefix=False)
                if not found:
                    found = auto_images[auto_cursor % len(auto_images)]
                    print(f"Otomatik kolaj görseli: {cname} -> {found.name}")
                auto_cursor += 1
                c_paths.append(found)
            out_img = BUILD_CACHE_DIR / f"collage_{idx}.png"
            build_collage_image(c_paths, out_img)
            img_path = out_img
        else:
            fname = str(item.get("image") or "").strip()
            found = None
            if fname and fname.lower() != "auto":
                found = find_file_in_dirs(fname, allow_prefix=False)
            if not found and item.get("fallback_image"):
                found = find_file_in_dirs(
                    str(item["fallback_image"]), allow_prefix=False
                )
            if not found:
                found = auto_images[auto_cursor % len(auto_images)]
                if fname and fname.lower() != "auto":
                    print(
                        f"Otomatik görsel eşleşmesi (Sahne {idx + 1}): "
                        f"{fname} -> {found.name}"
                    )
            auto_cursor += 1
            img_path = found

        resolved.append({
            "path": img_path,
            "weight": max(0.2, float(item.get("weight", 1.0))),
            "motion": item.get("motion"),
            "badge": item.get("badge"),
            "transition": item.get("transition") or default_tr,
        })

    print(
        f"Sahne planı hazır ({len(resolved)} sahne): "
        f"{[s['path'].name for s in resolved]}"
    )
    return resolved


def get_audio_duration(audio_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    out = subprocess.check_output(cmd, text=True).strip()
    return float(out)


def build_atempo_chain(speed: float) -> str:
    speed = max(0.25, float(speed))
    parts: list[str] = []
    while speed > 2.0:
        parts.append("atempo=2.0")
        speed /= 2.0
    while speed < 0.5:
        parts.append("atempo=0.5")
        speed /= 0.5
    parts.append(f"atempo={speed:.4f}")
    return ",".join(parts)


def norm_token(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def clean_script_words(script_text: str) -> list[str]:
    return [w for w in script_text.split() if norm_token(w)]


def word_weight(w: str) -> float:
    tok = norm_token(w)
    base = max(1.5, float(len(tok)))
    clean_end = w.rstrip("\"'”’)")
    last = clean_end[-1] if clean_end else ""
    if last in ".?!":
        base += 3.5
    elif last in ",;:":
        base += 1.5
    return base


def token_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) >= 4 and len(b) >= 4 and (a in b or b in a):
        return max(0.82, min(len(a), len(b)) / max(len(a), len(b)))
    return difflib.SequenceMatcher(None, a, b).ratio()


def fallback_timestamps(script_text: str, total_dur: float) -> list[dict]:
    raw_words = clean_script_words(script_text)
    if not raw_words:
        return []
    weights = [word_weight(w) for w in raw_words]
    total_w = sum(weights) or 1.0
    usable_dur = max(0.8, total_dur - 0.16)
    t = 0.04
    words = []
    for w, wt in zip(raw_words, weights):
        dur = usable_dur * (wt / total_w)
        words.append({"word": w, "start": t, "end": t + dur})
        t += dur
    return words


def normalize_whisper_words(
    raw_whisper: list[dict], extra_map: dict, script_tok_set: set[str]
) -> list[dict]:
    cleaned = []
    for w in raw_whisper:
        tok = norm_token(w["word"])
        if tok:
            ws = max(0.0, float(w["start"]))
            we = max(ws + 0.04, float(w["end"]))
            if we - ws > 1.2:
                ws = max(ws, we - 0.70)
            cleaned.append({"tok": tok, "start": ws, "end": we})

    patterns = list(DEFAULT_NUMBER_PATTERNS)
    for phrase, replacement in extra_map.items():
        seq = tuple(norm_token(x) for x in phrase.split() if norm_token(x))
        rep = norm_token(str(replacement))
        if seq and rep:
            patterns.append((seq, rep))
    patterns.sort(key=lambda p: len(p[0]), reverse=True)

    out = []
    i = 0
    while i < len(cleaned):
        matched = False
        for seq, rep in patterns:
            seq_len = len(seq)
            if i + seq_len <= len(cleaned):
                window = tuple(
                    cleaned[i + k]["tok"] for k in range(seq_len)
                )
                if window == seq:
                    out.append({
                        "tok": rep,
                        "start": cleaned[i]["start"],
                        "end": cleaned[i + seq_len - 1]["end"],
                    })
                    i += seq_len
                    matched = True
                    break
        if not matched:
            out.append(cleaned[i])
            i += 1

    merged = []
    i = 0
    while i < len(out):
        did_merge = False
        for span in (3, 2):
            if i + span <= len(out):
                comb = "".join(out[i + k]["tok"] for k in range(span))
                dur = out[i + span - 1]["end"] - out[i]["start"]
                if comb in script_tok_set and dur <= 2.2:
                    merged.append({
                        "tok": comb,
                        "start": out[i]["start"],
                        "end": out[i + span - 1]["end"],
                    })
                    i += span
                    did_merge = True
                    break
        if not did_merge:
            merged.append(out[i])
            i += 1
    return merged


def repair_drift_and_gaps(
    aligned: list[dict], s_weights: list[float], total_dur: float
) -> list[dict]:
    n = len(aligned)
    if n == 0:
        return aligned
    tot_w = sum(s_weights) or 1.0
    exp_t: list[float] = []
    cum = 0.0
    for wt in s_weights:
        exp_t.append(0.04 + max(0.6, total_dur - 0.16) * (cum / tot_w))
        cum += wt

    max_drift = max(2.0, total_dur * 0.14)
    valid = [
        abs(w["start"] - exp_t[i]) <= max_drift and (w["end"] - w["start"]) <= 1.8
        for i, w in enumerate(aligned)
    ]

    last_v = -1
    for i in range(n):
        if valid[i]:
            if last_v >= 0:
                actual_dt = aligned[i]["start"] - aligned[last_v]["end"]
                exp_dt = exp_t[i] - exp_t[last_v]
                if actual_dt > max(1.8, exp_dt * 2.1) or actual_dt < -0.05:
                    valid[i] = False
                    continue
            last_v = i

    repaired_spans = sum(1 for v in valid if not v)
    if repaired_spans:
        print(f"Altyazı kayma koruması: {repaired_spans} kelime yeniden hizalandı.")

    out = [dict(w) for w in aligned]
    i = 0
    while i < n:
        if valid[i]:
            i += 1
        else:
            j = i
            while j < n and not valid[j]:
                j += 1
            t0 = out[i - 1]["end"] if i > 0 else 0.04
            t1 = out[j]["start"] if j < n else (total_dur - 0.08)
            if t1 <= t0 + 0.05 * (j - i):
                t1 = min(total_dur - 0.04, t0 + 0.10 * (j - i))
            seg_w = [s_weights[k] for k in range(i, j)]
            w_sum = sum(seg_w) or 1.0
            cur = t0
            for k, wt in zip(range(i, j), seg_w):
                d = (t1 - t0) * (wt / w_sum)
                out[k]["start"] = cur
                out[k]["end"] = cur + d
                cur += d
            i = j

    for idx in range(n):
        if idx > 0:
            prev_s = out[idx - 1]["start"]
            if out[idx]["start"] < prev_s + 0.03:
                out[idx]["start"] = prev_s + 0.03
        if out[idx]["end"] < out[idx]["start"] + 0.05:
            out[idx]["end"] = out[idx]["start"] + 0.05
        out[idx]["start"] = min(out[idx]["start"], max(0.0, total_dur - 0.08))
        out[idx]["end"] = min(out[idx]["end"], total_dur)

    return out


def align_script_to_whisper(
    script_text: str,
    raw_whisper: list[dict],
    total_dur: float,
    extra_map: dict,
) -> list[dict]:
    script_words = clean_script_words(script_text)
    n_s = len(script_words)
    if n_s == 0:
        return []
    if not raw_whisper or total_dur <= 0.2:
        print("Altyazı hizalama: Whisper boş, orantılı zamanlama kullanılıyor.")
        return fallback_timestamps(script_text, total_dur)

    s_toks = [norm_token(w) for w in script_words]
    w_words = normalize_whisper_words(raw_whisper, extra_map, set(s_toks))
    n_w = len(w_words)
    if n_w == 0:
        print("Altyazı hizalama: Geçerli kelime yok, orantılı zamanlama.")
        return fallback_timestamps(script_text, total_dur)

    s_weights = [word_weight(w) for w in script_words]
    s_total_w = sum(s_weights) or 1.0
    s_rel: list[float] = []
    cum = 0.0
    for wt in s_weights:
        s_rel.append((cum + 0.5 * wt) / s_total_w)
        cum += wt

    w_rel = [
        min(1.0, max(0.0, 0.5 * (w["start"] + w["end"]) / total_dur))
        for w in w_words
    ]

    neg_inf = -1e9
    dp = [[neg_inf] * (n_w + 1) for _ in range(n_s + 1)]
    bt = [[0] * (n_w + 1) for _ in range(n_s + 1)]
    dp[0][0] = 0.0
    for i in range(1, n_s + 1):
        dp[i][0] = dp[i - 1][0] - 0.6
        bt[i][0] = 2
    for j in range(1, n_w + 1):
        dp[0][j] = dp[0][j - 1] - 0.4
        bt[0][j] = 3

    for i in range(1, n_s + 1):
        st = s_toks[i - 1]
        sr = s_rel[i - 1]
        for j in range(1, n_w + 1):
            best = dp[i - 1][j] - 0.6
            act = 2
            v3 = dp[i][j - 1] - 0.4
            if v3 > best:
                best = v3
                act = 3
            time_diff = abs(sr - w_rel[j - 1])
            if time_diff <= 0.14:
                sim = token_similarity(st, w_words[j - 1]["tok"])
                min_sim = 1.0 if len(st) <= 3 else 0.68
                if sim >= min_sim:
                    v1 = dp[i - 1][j - 1] + (3.2 * sim - 2.6 * time_diff)
                    if v1 > best:
                        best = v1
                        act = 1
            dp[i][j] = best
            bt[i][j] = act

    anchors: list[tuple[float, float] | None] = [None] * n_s
    i, j = n_s, n_w
    while i > 0 or j > 0:
        act = bt[i][j]
        if act == 1:
            ww = w_words[j - 1]
            if ww["end"] - ww["start"] <= 1.8:
                anchors[i - 1] = (ww["start"], ww["end"])
            i -= 1
            j -= 1
        elif act == 2:
            i -= 1
        else:
            j -= 1

    anchored_count = sum(1 for a in anchors if a is not None)
    coverage = anchored_count / n_s
    print(
        f"Altyazı hizalama: {anchored_count}/{n_s} kelime eşleşti "
        f"(%{coverage * 100:.0f})."
    )
    if coverage < 0.50:
        print("UYARI: Eşleşme oranı düşük; güvenli orantılı zamanlamaya geçildi.")
        return fallback_timestamps(script_text, total_dur)

    last_t = -1.0
    for idx in range(n_s):
        if anchors[idx] is not None:
            st, en = anchors[idx]
            if st < last_t - 0.05:
                anchors[idx] = None
            else:
                last_t = st

    aligned: list[dict] = [
        {"word": sw, "start": 0.0, "end": 0.0} for sw in script_words
    ]
    i = 0
    while i < n_s:
        if anchors[i] is not None:
            aligned[i]["start"], aligned[i]["end"] = anchors[i]
            i += 1
        else:
            j = i
            while j < n_s and anchors[j] is None:
                j += 1
            t0 = aligned[i - 1]["end"] if i > 0 else 0.02
            if j < n_s and anchors[j] is not None:
                t1 = anchors[j][0]
            else:
                t1 = max(t0 + 0.12 * (j - i), total_dur - 0.08)
            if t1 <= t0 + 0.04 * (j - i):
                t1 = t0 + 0.08 * (j - i)
            seg_w = [s_weights[k] for k in range(i, j)]
            w_sum = sum(seg_w) or 1.0
            cur_t = t0
            for k, wt in zip(range(i, j), seg_w):
                d = (t1 - t0) * (wt / w_sum)
                aligned[k]["start"] = cur_t
                aligned[k]["end"] = cur_t + d
                cur_t += d
            i = j

    return repair_drift_and_gaps(aligned, s_weights, total_dur)


def extract_hint_terms(script_text: str) -> str:
    hints: list[str] = []
    seen: set[str] = set()
    for raw in script_text.split():
        cleaned = raw.strip(".,?!\"'”’()—-")
        if not cleaned:
            continue
        has_digit = any(ch.isdigit() for ch in cleaned)
        is_special = has_digit or cleaned.isupper() or "-" in cleaned
        if is_special and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            hints.append(cleaned)
    return ", ".join(hints[:12])


def get_raw_word_timestamps(
    audio_path: Path, script_text: str, raw_dur: float, extra_map: dict
) -> list[dict]:
    raw_whisper: list[dict] = []
    try:
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            print("faster-whisper kuruluyor...")
            subprocess.check_call(
                [sys.executable, "-m", "pip", "install", "-q", "faster-whisper"]
            )
            from faster_whisper import WhisperModel

        print("Ses analiz ediliyor (small.en)...")
        model = WhisperModel("small.en", device="cpu", compute_type="int8")
        hint_prompt = extract_hint_terms(script_text) or None
        segments, _ = model.transcribe(
            str(audio_path),
            word_timestamps=True,
            initial_prompt=hint_prompt,
            condition_on_previous_text=False,
            vad_filter=False,
        )
        for seg in segments:
            if seg.words:
                for w in seg.words:
                    txt = w.word.strip()
                    if txt:
                        ws = max(0.0, float(w.start))
                        we = max(ws + 0.04, float(w.end))
                        raw_whisper.append({
                            "word": txt,
                            "start": ws,
                            "end": we,
                        })
        if raw_whisper:
            print(
                f"Whisper: {len(raw_whisper)} kelime "
                f"({raw_whisper[0]['start']:.2f}s .. {raw_whisper[-1]['end']:.2f}s)"
            )
    except Exception as e:
        print(f"Whisper uyarısı, yedek zamanlamaya geçiliyor: {e}")

    return align_script_to_whisper(script_text, raw_whisper, raw_dur, extra_map)


def resolve_listen_break(
    cfg_lb: dict | None,
    aligned_raw: list[dict],
    raw_voice_dur: float,
    voice_speed: float,
    voice_delay: float,
    ordered_sfx: list[Path],
) -> dict | None:
    if not cfg_lb:
        return None
    sfx_name = cfg_lb.get("sfx")
    sfx_path = (
        resolve_sfx_file(str(sfx_name), ordered_sfx)
        if sfx_name
        else None
    )
    if not sfx_path:
        print(f"Listen molası SFX bulunamadı ({sfx_name}); mola atlanıyor.")
        return None

    target = cfg_lb.get("after_word")
    idx = None
    if isinstance(target, int) and 0 <= target < len(aligned_raw):
        idx = target
    elif isinstance(target, str):
        t_norm = norm_token(target)
        for i, item in enumerate(aligned_raw):
            if norm_token(item["word"]) == t_norm:
                idx = i
                break

    if idx is None:
        print(f"Listen molası kelimesi bulunamadı ({target}); atlanıyor.")
        return None

    pause_dur = max(0.5, float(cfg_lb.get("duration", 2.0)))
    raw_split = min(raw_voice_dur, aligned_raw[idx]["end"] + 0.04)
    is_mid = 0.15 < raw_split < raw_voice_dur - 0.12
    split_out = raw_split / voice_speed if is_mid else raw_voice_dur / voice_speed
    pause_start = voice_delay + split_out
    pause_end = pause_start + pause_dur

    return {
        "after_idx": idx,
        "is_mid": is_mid,
        "split_out": split_out,
        "pause_dur": pause_dur,
        "pause_start": pause_start,
        "pause_end": pause_end,
        "sfx_path": sfx_path,
        "label": str(cfg_lb.get("label") or "LISTEN."),
    }


def fmt_ass_time(sec: float) -> str:
    cs_total = max(0, int(round(sec * 100)))
    cs = cs_total % 100
    s_total = cs_total // 100
    s = s_total % 60
    m = (s_total // 60) % 60
    h = s_total // 3600
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def esc_ass(text: str) -> str:
    return text.replace("\\", "").replace("{", "").replace("}", "")


def generate_ass(
    words: list[dict],
    scenes_meta: list[dict],
    total_video_dur: float,
    out_path: Path,
    safe_zone: dict,
    listen_info: dict | None,
    poll_cfg: dict | None,
) -> None:
    ml = int(safe_zone.get("margin_l", 80))
    mr = int(safe_zone.get("margin_r", 80))
    sub_align = int(safe_zone.get("sub_alignment", 5))
    sub_mv = int(safe_zone.get("sub_margin_v", 0))
    badge_mv = int(safe_zone.get("badge_margin_v", 305))
    poll_y = int(safe_zone.get("poll_y", 820))
    center_x = (ml + (1080 - mr)) // 2

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, "
        "SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
        "MarginV, Encoding\n"
        f"Style: Default,DejaVu Sans,74,&H00FFFFFF,&H0000FFFF,"
        f"&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,8,3,{sub_align},"
        f"{ml},{mr},{sub_mv},1\n"
        f"Style: Badge,DejaVu Sans,46,&H0000FFFF,&H00FFFFFF,"
        f"&H99000000,&H99000000,-1,0,0,0,100,100,2,0,3,14,0,8,{ml},{mr},"
        f"{badge_mv},1\n"
        f"Style: Listen,DejaVu Sans,108,&H0000FFFF,&H00FFFFFF,"
        f"&H00000000,&H90000000,-1,0,0,0,100,100,3,0,1,10,4,5,{ml},{mr},"
        "0,1\n"
        f"Style: Poll,DejaVu Sans,54,&H00FFFFFF,&H0000FFFF,"
        f"&HCC000000,&HCC000000,-1,0,0,0,100,100,1,0,3,22,0,5,{ml},{mr},"
        "0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text\n"
    )

    chunks: list[list[dict]] = []
    cur: list[dict] = []
    cur_len = 0

    for w in words:
        txt = w["word"]
        pause_gap = (w["start"] - cur[-1]["end"]) if cur else 0.0
        too_long = cur_len + len(txt) > 19
        if cur and (pause_gap > 0.35 or len(cur) >= 3 or too_long):
            chunks.append(cur)
            cur = []
            cur_len = 0
        cur.append(w)
        cur_len += len(txt) + 1
        end_ch = txt.rstrip("\"'”’)")[-1:] if txt.rstrip("\"'”’)") else ""
        if end_ch in ".?!,":
            chunks.append(cur)
            cur = []
            cur_len = 0
    if cur:
        chunks.append(cur)

    idx = 0
    while idx < len(chunks):
        if len(chunks[idx]) == 1:
            word_txt = chunks[idx][0]["word"]
            if (
                word_txt.rstrip("\"'”’)").endswith(",")
                and idx + 1 < len(chunks)
                and len(chunks[idx + 1]) <= 2
            ):
                comb_len = len(
                    " ".join(w["word"] for w in chunks[idx] + chunks[idx + 1])
                )
                gap_next = chunks[idx + 1][0]["start"] - chunks[idx][0]["end"]
                if comb_len <= 19 and gap_next <= 0.65:
                    chunks[idx + 1] = chunks[idx] + chunks[idx + 1]
                    chunks.pop(idx)
                    continue
            if idx > 0 and len(chunks[idx - 1]) == 3:
                prev_last = chunks[idx - 1][-1]
                cur_first = chunks[idx][0]
                gap_prev = cur_first["start"] - prev_last["end"]
                prev_end = prev_last["word"].rstrip("\"'”’)")[-1:]
                if prev_end not in ".?!," and gap_prev <= 0.65:
                    moved = chunks[idx - 1].pop()
                    chunks[idx].insert(0, moved)
        idx += 1

    lines = [header]

    for c_idx, chunk in enumerate(chunks):
        is_last_chunk = c_idx == len(chunks) - 1
        next_chunk_start = None if is_last_chunk else chunks[c_idx + 1][0]["start"]

        for i, active in enumerate(chunk):
            start = min(active["start"], max(0.0, total_video_dur - 0.10))
            if i + 1 < len(chunk):
                next_s = chunk[i + 1]["start"]
                end = next_s if next_s > start else start + 0.04
            else:
                if is_last_chunk:
                    tail = max(active["end"] + 0.35, start + 0.25)
                    end = min(total_video_dur - 0.03, tail)
                else:
                    end = active["end"] + 0.10
                    if next_chunk_start is not None:
                        cap = (
                            next_chunk_start
                            if next_chunk_start > start
                            else start + 0.04
                        )
                        end = min(end, cap)
            end = max(start + 0.04, min(total_video_dur - 0.02, end))

            parts = []
            for j, item in enumerate(chunk):
                word_up = esc_ass(item["word"].upper())
                if j == i:
                    hl_on = r"{\c&H00FFFF&\fscx108\fscy108}"
                    hl_off = r"{\c&HFFFFFF&\fscx100\fscy100}"
                    parts.append(hl_on + word_up + hl_off)
                else:
                    parts.append(word_up)
            dialogue = " ".join(parts)
            lines.append(
                f"Dialogue: 0,{fmt_ass_time(start)},{fmt_ass_time(end)},"
                f"Default,,0,0,0,,{dialogue}\n"
            )

    merged_badges: list[tuple[str, float, float]] = []
    for sm in scenes_meta:
        badge = sm.get("badge")
        if not badge:
            continue
        b_txt = esc_ass(str(badge).upper())
        if merged_badges and merged_badges[-1][0] == b_txt:
            prev_t, prev_s, _ = merged_badges[-1]
            merged_badges[-1] = (prev_t, prev_s, sm["end"])
        else:
            merged_badges.append((b_txt, sm["start"], sm["end"]))

    for b_txt, bs, be in merged_badges:
        lines.append(
            f"Dialogue: 1,{fmt_ass_time(bs)},{fmt_ass_time(be)},"
            f"Badge,,0,0,0,,{b_txt}\n"
        )

    if listen_info:
        l_txt = esc_ass(listen_info["label"].upper())
        lines.append(
            f"Dialogue: 2,{fmt_ass_time(listen_info['pause_start'])},"
            f"{fmt_ass_time(listen_info['pause_end'])},Listen,,0,0,0,,"
            rf"{{\pos({center_x},960)}}{l_txt}" + "\n"
        )

    if poll_cfg and poll_cfg.get("options"):
        p_dur = max(1.0, float(poll_cfg.get("duration", 2.4)))
        p_start = max(0.0, total_video_dur - p_dur)
        p_title = esc_ass(str(poll_cfg.get("title", "COMMENT ONE")).upper())
        p_opts = [esc_ass(str(o).upper()) for o in poll_cfg["options"]]
        p_body = r"\N".join([p_title] + p_opts)
        lines.append(
            f"Dialogue: 2,{fmt_ass_time(p_start)},"
            f"{fmt_ass_time(total_video_dur - 0.03)},Poll,,0,0,0,,"
            rf"{{\pos({center_x},{poll_y})}}{p_body}" + "\n"
        )

    out_path.write_text("".join(lines), encoding="utf-8")
    print(f"Altyazı + katmanlar oluşturuldu ({len(chunks)} blok): {out_path}")


def build_video() -> None:
    cfg = load_config()
    script_text = (cfg.get("script_text") or DEFAULT_SCRIPT_TEXT).strip()
    voice_speed = float(cfg.get("voice_speed", 1.15))
    voice_delay = float(cfg.get("voice_delay", 0.18))
    fade_dur = max(0.0, float(cfg.get("fade_dur", 0.0)))
    zoom_strength = max(0.0, min(0.15, float(cfg.get("zoom_strength", 0.06))))
    bgm_vol = max(0.0, float(cfg.get("bgm_volume", 0.0)))
    poll_cfg = cfg.get("poll")
    end_hold = float(cfg.get("end_hold", 1.2 if poll_cfg else 0.0))
    cfg_audio = cfg.get("audio") or {}
    cfg_sfx_events = cfg.get("sfx_events") or []

    scenes = resolve_scenes(cfg)
    voice = resolve_voice_file(cfg, script_text)
    bgm = find_bgm_file(voice, cfg_audio, bgm_vol)
    ordered_sfx = list_ordered_sfx_candidates(voice, bgm)
    if ordered_sfx:
        print(
            f"Bulunan SFX sırası ({len(ordered_sfx)}): "
            f"{[p.name for p in ordered_sfx]}"
        )
    sfx1, sfx2 = (None, None) if cfg_sfx_events else find_sfx_files(cfg_audio)

    raw_voice_dur = get_audio_duration(voice)
    if raw_voice_dur < 8.0:
        print(
            f"UYARI: Ses dosyası çok kısa görünüyor ({raw_voice_dur:.2f}s): {voice}"
        )

    voice_dur = raw_voice_dur / voice_speed
    aligned_raw = get_raw_word_timestamps(
        voice, script_text, raw_voice_dur, cfg.get("number_map") or {}
    )
    listen_info = resolve_listen_break(
        cfg.get("listen_break"),
        aligned_raw,
        raw_voice_dur,
        voice_speed,
        voice_delay,
        ordered_sfx,
    )
    pause_dur = listen_info["pause_dur"] if listen_info else 0.0

    n = len(scenes)
    fade = fade_dur if (n > 1 and fade_dur > 0.01) else 0.0
    target_dur = voice_delay + voice_dur + pause_dur + end_hold + 0.20

    total_weight = sum(s["weight"] for s in scenes)
    clip_frames: list[int] = []
    clip_durs: list[float] = []
    for s in scenes:
        raw_d = (target_dur + (n - 1) * fade) * (s["weight"] / total_weight)
        fr = max(15, int(round(raw_d * FPS)))
        clip_frames.append(fr)
        clip_durs.append(fr / FPS)

    scene_starts: list[float] = [0.0]
    join_durs: list[float] = []
    cum_end = clip_durs[0]
    for i in range(1, n):
        tr_d = (
            min(fade, clip_durs[i - 1] * 0.45, clip_durs[i] * 0.45)
            if fade > 0
            else 0.0
        )
        offset = max(0.05, cum_end - tr_d)
        join_durs.append(tr_d)
        scene_starts.append(offset)
        cum_end = offset + clip_durs[i]

    total_video_dur = cum_end
    scenes_meta = []
    for i, s in enumerate(scenes):
        s_end = scene_starts[i + 1] if i + 1 < n else total_video_dur
        scenes_meta.append({
            "start": scene_starts[i],
            "end": s_end,
            "badge": s["badge"],
        })

    sfx_events = (
        resolve_sfx_events(cfg_sfx_events, scene_starts, total_video_dur, ordered_sfx)
        if cfg_sfx_events
        else []
    )

    print(
        f"Ses: {voice} ({raw_voice_dur:.2f}s) | Çoklu SFX: {len(sfx_events)} | "
        f"BGM: {bgm} | Listen: {bool(listen_info)}"
    )
    print(
        f"Sahne: {n} | Hız: {voice_speed}x | Final Video: {total_video_dur:.2f}s"
    )

    words_out: list[dict] = []
    for i, w in enumerate(aligned_raw):
        shift = (
            pause_dur
            if (listen_info and listen_info["is_mid"] and i > listen_info["after_idx"])
            else 0.0
        )
        words_out.append({
            "word": w["word"],
            "start": (w["start"] / voice_speed) + voice_delay + shift,
            "end": (w["end"] / voice_speed) + voice_delay + shift,
        })
    if words_out:
        words_out[0]["start"] = 0.00

    generate_ass(
        words_out,
        scenes_meta,
        total_video_dur,
        SUBS_FILE,
        cfg["safe_zone"],
        listen_info,
        poll_cfg,
    )

    cmd = ["ffmpeg", "-y"]
    for s in scenes:
        cmd += ["-i", str(s["path"])]

    voice_idx = n
    cmd += ["-i", str(voice)]
    next_idx = voice_idx + 1

    voice2_idx = None
    if listen_info and listen_info["is_mid"]:
        voice2_idx = next_idx
        cmd += ["-i", str(voice)]
        next_idx += 1

    sfx_event_indices: list[tuple[int, dict]] = []
    for ev in sfx_events:
        sfx_event_indices.append((next_idx, ev))
        cmd += ["-i", str(ev["path"])]
        next_idx += 1

    sfx1_idx = None
    if sfx1:
        sfx1_idx = next_idx
        cmd += ["-i", str(sfx1)]
        next_idx += 1

    listen_idx = None
    if listen_info:
        listen_idx = next_idx
        cmd += ["-i", str(listen_info["sfx_path"])]
        next_idx += 1

    sfx2_mid_idx = None
    sfx2_end_idx = None
    if sfx2:
        if n >= 3 and not listen_info:
            sfx2_mid_idx = next_idx
            cmd += ["-i", str(sfx2)]
            next_idx += 1
        near_end_break = (
            listen_info and (total_video_dur - listen_info["pause_end"] < 2.0)
        )
        if not near_end_break:
            sfx2_end_idx = next_idx
            cmd += ["-i", str(sfx2)]
            next_idx += 1

    bgm_idx = None
    if bgm:
        bgm_idx = next_idx
        cmd += ["-stream_loop", "-1", "-i", str(bgm)]
        next_idx += 1

    filters: list[str] = []
    default_motions = ("zoom_in", "zoom_out", "zoom_in", "pan_right")
    z_max = 1.0 + zoom_strength

    for i, s in enumerate(scenes):
        fr = clip_frames[i]
        denom = max(1, fr - 1)
        motion = str(s.get("motion") or default_motions[i % 4]).lower()
        if motion == "zoom_in" and zoom_strength > 0:
            zp = (
                f"z='1.0+{zoom_strength:.3f}*min(on/{denom},1)':"
                "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            )
        elif motion == "zoom_out" and zoom_strength > 0:
            zp = (
                f"z='{z_max:.3f}-{zoom_strength:.3f}*min(on/{denom},1)':"
                "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            )
        elif motion == "pan_right" and zoom_strength > 0:
            zp = (
                f"z='{z_max:.3f}':x='(iw-iw/zoom)*min(on/{denom},1)':"
                "y='ih/2-(ih/zoom/2)'"
            )
        elif motion == "pan_left" and zoom_strength > 0:
            zp = (
                f"z='{z_max:.3f}':x='(iw-iw/zoom)*(1-min(on/{denom},1))':"
                "y='ih/2-(ih/zoom/2)'"
            )
        else:
            zp = "z='1.0':x='0':y='0'"

        filters.append(
            f"[{i}:v]scale=2160:3840:force_original_aspect_ratio=increase,"
            f"crop=2160:3840,setsar=1,format=yuv420p,"
            f"zoompan={zp}:d={fr}:s=1080x1920:fps={FPS},"
            f"fps={FPS},settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p,setsar=1[v{i}]"
        )

    if n == 1:
        cur_v = "v0"
    elif fade <= 0.01:
        all_v = "".join(f"[v{i}]" for i in range(n))
        filters.append(f"{all_v}concat=n={n}:v=1:a=0,setpts=PTS-STARTPTS[vcat]")
        cur_v = "vcat"
    else:
        cur_v = "v0"
        for i in range(1, n):
            out_v = f"vx{i}"
            tr_d = join_durs[i - 1]
            tr_name = str(scenes[i].get("transition") or "fade").lower()
            if tr_name not in ALLOWED_XFADE:
                tr_name = "fade"
            offset = scene_starts[i]
            filters.append(
                f"[{cur_v}][v{i}]xfade=transition={tr_name}:"
                f"duration={tr_d:.3f}:offset={offset:.3f}[{out_v}]"
            )
            cur_v = out_v

    sub_escaped = (
        SUBS_FILE.as_posix()
        .replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
    )
    filters.append(f"[{cur_v}]ass='{sub_escaped}',format=yuv420p[vout]")

    norm_a = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
    atempo_chain = build_atempo_chain(voice_speed)
    mix_labels: list[str] = []

    if listen_info and listen_info["is_mid"] and voice2_idx is not None:
        split_out = listen_info["split_out"]
        f_out_st = max(0.0, split_out - 0.04)
        concat_parts: list[str] = []
        if voice_delay > 0.005:
            filters.append(
                f"anullsrc=r=44100:cl=stereo,"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"atrim=0:{voice_delay:.3f},asetpts=PTS-STARTPTS[a_vlead]"
            )
            concat_parts.append("[a_vlead]")
        filters.append(
            f"[{voice_idx}:a]{norm_a},{atempo_chain},"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"atrim=0:{split_out:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={f_out_st:.3f}:d=0.04[a_v1]"
        )
        concat_parts.append("[a_v1]")
        filters.append(
            f"anullsrc=r=44100:cl=stereo,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"atrim=0:{pause_dur:.3f},asetpts=PTS-STARTPTS[a_vgap]"
        )
        concat_parts.append("[a_vgap]")
        filters.append(
            f"[{voice2_idx}:a]{norm_a},{atempo_chain},"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"atrim=start={split_out:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=0.03[a_v2]"
        )
        concat_parts.append("[a_v2]")
        filters.append(
            f"{''.join(concat_parts)}"
            f"concat=n={len(concat_parts)}:v=0:a=1,"
            f"apad=whole_dur={total_video_dur:.3f},atrim=0:{total_video_dur:.3f}"
            "[a_voice]"
        )
        mix_labels.append("[a_voice]")
    else:
        d_ms = max(0, int(round(voice_delay * 1000)))
        filters.append(
            f"[{voice_idx}:a]{norm_a},{atempo_chain},adelay={d_ms}|{d_ms},"
            f"apad=whole_dur={total_video_dur:.3f},atrim=0:{total_video_dur:.3f}"
            "[a_voice]"
        )
        mix_labels.append("[a_voice]")

    for k_ev, (ev_idx, ev) in enumerate(sfx_event_indices):
        dur = ev["dur"]
        fo_d = ev["fade_out"]
        fo_st = max(0.0, dur - fo_d)
        ev_ms = max(0, int(round(ev["start"] * 1000)))
        vol = ev["volume"]
        label = f"[a_ev{k_ev}]"
        filters.append(
            f"[{ev_idx}:a]{norm_a},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={fo_st:.3f}:d={fo_d:.3f},volume={vol:.3f},"
            f"adelay={ev_ms}|{ev_ms},"
            f"apad=whole_dur={total_video_dur:.3f},atrim=0:{total_video_dur:.3f}"
            f"{label}"
        )
        mix_labels.append(label)

    if sfx1_idx is not None and sfx1 is not None:
        sfx1_vol = float(cfg.get("sfx1_volume", 0.65))
        sfx1_dur = max(0.1, min(get_audio_duration(sfx1), 2.3))
        f1_st = min(0.55, max(0.0, sfx1_dur - 0.15))
        f1_d = max(0.05, sfx1_dur - f1_st)
        filters.append(
            f"[{sfx1_idx}:a]{norm_a},atrim=0:{sfx1_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={f1_st:.3f}:d={f1_d:.3f},volume={sfx1_vol:.3f},"
            f"apad=whole_dur={total_video_dur:.3f},atrim=0:{total_video_dur:.3f}"
            "[a_sfx1]"
        )
        mix_labels.append("[a_sfx1]")

    if listen_idx is not None and listen_info is not None:
        lb_dur = max(
            0.1,
            min(
                get_audio_duration(listen_info["sfx_path"]),
                listen_info["pause_dur"],
            ),
        )
        lb_ms = max(0, int(round(listen_info["pause_start"] * 1000)))
        lb_fd = max(0.05, min(0.25, lb_dur * 0.3))
        filters.append(
            f"[{listen_idx}:a]{norm_a},atrim=0:{lb_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={max(0.0, lb_dur - lb_fd):.3f}:d={lb_fd:.3f},"
            f"volume=0.80,adelay={lb_ms}|{lb_ms},"
            f"apad=whole_dur={total_video_dur:.3f},atrim=0:{total_video_dur:.3f}"
            "[a_listen]"
        )
        mix_labels.append("[a_listen]")

    sfx2_dur_raw = get_audio_duration(sfx2) if sfx2 is not None else 0.0
    sfx2_vol = float(cfg.get("sfx2_volume", 0.35))

    if sfx2_mid_idx is not None:
        mid_start = scene_starts[3] if n >= 4 else scene_starts[1]
        d2m = max(0.1, min(sfx2_dur_raw, 2.0, max(0.1, total_video_dur - mid_start)))
        f2m_d = max(0.05, min(0.40, d2m * 0.4))
        mid_ms = max(0, int(round(mid_start * 1000)))
        filters.append(
            f"[{sfx2_mid_idx}:a]{norm_a},atrim=0:{d2m:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={max(0.0, d2m - f2m_d):.3f}:d={f2m_d:.3f},"
            f"volume={sfx2_vol:.3f},adelay={mid_ms}|{mid_ms},"
            f"apad=whole_dur={total_video_dur:.3f},atrim=0:{total_video_dur:.3f}"
            "[a_sfx2_mid]"
        )
        mix_labels.append("[a_sfx2_mid]")

    if sfx2_end_idx is not None:
        end_start = scene_starts[-1] if n >= 2 else max(0.0, total_video_dur - 3.5)
        d2e = max(0.1, min(sfx2_dur_raw, 3.0, max(0.1, total_video_dur - end_start)))
        f2e_d = max(0.05, min(0.55, d2e * 0.4))
        end_ms = max(0, int(round(end_start * 1000)))
        filters.append(
            f"[{sfx2_end_idx}:a]{norm_a},atrim=0:{d2e:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={max(0.0, d2e - f2e_d):.3f}:d={f2e_d:.3f},"
            f"volume={min(0.55, sfx2_vol + 0.08):.3f},adelay={end_ms}|{end_ms},"
            f"apad=whole_dur={total_video_dur:.3f},atrim=0:{total_video_dur:.3f}"
            "[a_sfx2_end]"
        )
        mix_labels.append("[a_sfx2_end]")

    if bgm_idx is not None:
        bgm_start = max(0.0, float(cfg.get("bgm_start", 0.0)))
        fade_bgm_d = min(1.2, total_video_dur)
        fade_bgm_st = max(0.0, total_video_dur - fade_bgm_d)
        filters.append(
            f"[{bgm_idx}:a]{norm_a},"
            f"atrim=start={bgm_start:.3f}:duration={total_video_dur:.3f},"
            f"asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.25,"
            f"afade=t=out:st={fade_bgm_st:.3f}:d={fade_bgm_d:.3f},"
            f"volume={bgm_vol:.3f}[a_bgm]"
        )
        mix_labels.append("[a_bgm]")

    if len(mix_labels) == 1:
        filters.append(
            f"{mix_labels[0]}alimiter=limit=0.95:level=disabled[aout]"
        )
    else:
        filters.append(
            f"{''.join(mix_labels)}"
            f"amix=inputs={len(mix_labels)}:duration=first:"
            "dropout_transition=0:normalize=0,"
            "alimiter=limit=0.95:level=disabled[aout]"
        )

    cmd += [
        "-filter_complex", ";".join(filters),
        "-map", "[vout]",
        "-map", "[aout]",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        "-c:a", "aac",
        "-b:a", "192k",
        "-ar", "44100",
        "-ac", "2",
        "-t", f"{total_video_dur:.3f}",
        "-movflags", "+faststart",
        str(OUTPUT_FILE),
    ]

    print("FFmpeg render başlıyor...")
    subprocess.run(cmd, check=True)
    size_mb = OUTPUT_FILE.stat().st_size / (1024 * 1024)
    print(f"Tamamlandı! Çıktı: {OUTPUT_FILE} ({size_mb:.2f} MB)")


if __name__ == "__main__":
    build_video()
