import re
import sys
import difflib
import subprocess
from pathlib import Path

ASSETS_DIR = Path("assets")
OUTPUT_FILE = Path("final_shorts.mp4")
SUBS_FILE = Path("subtitles.ass")

SCRIPT_TEXT = (
    "Why did America ban and crush the Nissan R34 GT-R? "
    "In 1999, Nissan never crash-tested its twin-turbo RB26 beast for America. "
    "Feds raided garages, seized illegal imports, and smashed them into scrap. "
    "After 25 years, it's finally legal. Would you buy one?"
)

FPS = 30
FADE_DUR = 0.18
VOICE_SPEED = 1.04   # Adam'ın tok tonunu korur
VOICE_DELAY = 0.35   # İlk 0.35 sn saf egzoz patlaması, sonra Adam net girer
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".jfif", ".bmp", ".avif"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}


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


def find_audio(target_stem: str) -> Path | None:
    target = target_stem.lower()
    for d in get_search_dirs():
        for f in sorted(d.iterdir()):
            if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                if clean_stem(f, AUDIO_EXTS) == target:
                    return f
    return None


def find_sfx_files(voice_path: Path, bgm_path: Path | None) -> tuple[Path | None, Path | None]:
    sfx1 = find_audio("sfx1")
    sfx2 = find_audio("sfx2")

    excluded = {voice_path.resolve()}
    if bgm_path:
        excluded.add(bgm_path.resolve())
    if sfx1:
        excluded.add(sfx1.resolve())
    if sfx2:
        excluded.add(sfx2.resolve())

    ignored_stems = {"voice", "orta", "en güzeli", "en guzeli", "bgm"}
    extras: list[Path] = []
    for d in get_search_dirs():
        for f in sorted(d.iterdir()):
            if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                res = f.resolve()
                stem = clean_stem(f, AUDIO_EXTS)
                if res not in excluded and stem not in ignored_stems:
                    extras.append(f)
                    excluded.add(res)

    if not sfx1 and extras:
        for f in extras:
            s = clean_stem(f, AUDIO_EXTS)
            if any(k in s for k in ("sfx1", "egzoz", "egozo", "pat")):
                sfx1 = f
                extras.remove(f)
                break
        if not sfx1 and extras:
            sfx1 = extras.pop(0)

    if not sfx2 and extras:
        for f in extras:
            s = clean_stem(f, AUDIO_EXTS)
            if any(k in s for k in ("sfx2", "ses", "iyi", "turbo", "rev")):
                sfx2 = f
                extras.remove(f)
                break
        if not sfx2 and extras:
            sfx2 = extras.pop(0)

    return sfx1, sfx2


def find_numbered_images() -> list[Path]:
    for d in get_search_dirs():
        all_files = sorted(d.iterdir())
        print(f"[{d}] içindeki dosyalar:", [f.name for f in all_files if f.is_file()])
        images = [f for f in all_files if f.is_file() and f.suffix.lower() in IMAGE_EXTS]
        if images:
            def sort_key(p: Path):
                stem = clean_stem(p, IMAGE_EXTS)
                nums = re.findall(r"\d+", stem)
                return (int(nums[0]) if nums else 0, p.name.lower())

            images.sort(key=sort_key)
            print("Kullanılacak fotoğraflar (sıralı):", [img.name for img in images])
            return images

    raise FileNotFoundError("assets/ klasöründe hiç görsel bulunamadı!")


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


def norm_token(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def fallback_timestamps(script_text: str, total_dur: float) -> list[dict]:
    raw_words = script_text.split()
    weights = [len(w) + (3 if w[-1] in ".?!" else 1 if w[-1] == "," else 0) for w in raw_words]
    total_w = sum(weights)
    usable_dur = max(1.0, total_dur - 0.20)
    t = 0.05
    words = []
    for w, wt in zip(raw_words, weights):
        dur = usable_dur * (wt / total_w)
        words.append({"word": w, "start": t, "end": t + dur})
        t += dur
    return words


def normalize_whisper_words(raw_whisper: list[dict]) -> list[dict]:
    """Whisper'ın yazıyla çıktığı sayıları (nineteen ninety nine -> 1999 vb.) rakama çevirir."""
    cleaned = []
    for w in raw_whisper:
        tok = norm_token(w["word"])
        if tok:
            cleaned.append({
                "tok": tok,
                "start": float(w["start"]),
                "end": float(w["end"]),
            })

    patterns = [
        (("nineteen", "ninety", "nine"), "1999"),
        (("thirty", "four"), "34"),
        (("twenty", "six"), "26"),
        (("twenty", "five"), "25"),
    ]
    out = []
    i = 0
    while i < len(cleaned):
        matched = False
        for seq, rep in patterns:
            L = len(seq)
            if i + L <= len(cleaned) and tuple(cleaned[i + k]["tok"] for k in range(L)) == seq:
                out.append({
                    "tok": rep,
                    "start": cleaned[i]["start"],
                    "end": cleaned[i + L - 1]["end"],
                })
                i += L
                matched = True
                break
        if not matched:
            out.append(cleaned[i])
            i += 1
    return out


def align_script_to_whisper(script_text: str, raw_whisper: list[dict], total_dur: float) -> list[dict]:
    """Karakter bazlı monoton hizalama: çift geçen kelimelerde (Nissan/America) kayma yapmaz."""
    if not raw_whisper:
        return fallback_timestamps(script_text, total_dur)

    w_words = normalize_whisper_words(raw_whisper)
    if not w_words:
        return fallback_timestamps(script_text, total_dur)

    # Her Whisper karakterine tam zaman aralığı ata (sessizlik uzamasını keserek)
    w_chars: list[tuple[str, float, float]] = []
    for w in w_words:
        tok = w["tok"]
        ws, we = w["start"], w["end"]
        if we - ws > 1.0:
            ws = max(ws, we - 0.75)
        dur = max(0.04, we - ws)
        n_ch = len(tok)
        for k, ch in enumerate(tok):
            cs = ws + dur * (k / n_ch)
            ce = ws + dur * ((k + 1) / n_ch)
            w_chars.append((ch, cs, ce))

    w_str = "".join(ch for ch, _, _ in w_chars)

    script_words = script_text.split()
    s_parts: list[str] = []
    word_spans: list[tuple[int, int]] = []
    pos = 0
    for sw in script_words:
        tok = norm_token(sw)
        s_parts.append(tok)
        word_spans.append((pos, pos + len(tok)))
        pos += len(tok)
    s_str = "".join(s_parts)

    sm = difflib.SequenceMatcher(None, s_str, w_str, autojunk=False)
    char_map: dict[int, tuple[float, float]] = {}
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            char_map[a + k] = (w_chars[b + k][1], w_chars[b + k][2])

    anchors: list[tuple[float, float] | None] = []
    for cs, ce in word_spans:
        span_len = max(1, ce - cs)
        hits = [char_map[p] for p in range(cs, ce) if p in char_map]
        if len(hits) / span_len >= 0.45:
            st = min(h[0] for h in hits)
            en = max(h[1] for h in hits)
            # Tek kelime 1.2 sn'den uzun görünüyorsa yanlış eşleşmedir -> ara değerle doldur
            if en - st <= 1.2:
                anchors.append((st, en))
            else:
                anchors.append(None)
        else:
            anchors.append(None)

    if not any(anchors):
        return fallback_timestamps(script_text, total_dur)

    # Eksik kalan kelimeleri iki sağlam çıpa arasına orantılı dağıt
    aligned: list[dict] = [{"word": sw, "start": 0.0, "end": 0.0} for sw in script_words]
    i = 0
    n_words = len(script_words)
    while i < n_words:
        if anchors[i] is not None:
            aligned[i]["start"], aligned[i]["end"] = anchors[i]
            i += 1
        else:
            j = i
            while j < n_words and anchors[j] is None:
                j += 1
            t0 = aligned[i - 1]["end"] if i > 0 else 0.02
            t1 = anchors[j][0] if j < n_words else max(t0 + 0.25 * (j - i), total_dur - 0.1)
            if t1 <= t0 + 0.06 * (j - i):
                t1 = t0 + 0.12 * (j - i)
            weights = [max(1, len(norm_token(script_words[k]))) for k in range(i, j)]
            w_sum = sum(weights)
            cur_t = t0
            for k, wt in zip(range(i, j), weights):
                d = (t1 - t0) * (wt / w_sum)
                aligned[k]["start"] = cur_t
                aligned[k]["end"] = cur_t + d
                cur_t += d
            i = j

    # Monoton akışı garanti altına al
    for idx in range(len(aligned)):
        if idx > 0 and aligned[idx]["start"] < aligned[idx - 1]["start"] + 0.04:
            aligned[idx]["start"] = max(aligned[idx - 1]["end"], aligned[idx - 1]["start"] + 0.06)
        if aligned[idx]["end"] < aligned[idx]["start"] + 0.06:
            aligned[idx]["end"] = aligned[idx]["start"] + 0.08

    return aligned


def get_word_timestamps(audio_path: Path, script_text: str, raw_dur: float) -> list[dict]:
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

        print("Ses analiz ediliyor (small.en ile yüksek hassasiyetli senkron)...")
        model = WhisperModel("small.en", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(
            str(audio_path),
            word_timestamps=True,
            initial_prompt=script_text,
            vad_filter=False,
        )

        for seg in segments:
            if seg.words:
                for w in seg.words:
                    txt = w.word.strip()
                    if txt:
                        raw_whisper.append({
                            "word": txt,
                            "start": max(0.0, float(w.start)),
                            "end": max(float(w.start) + 0.05, float(w.end)),
                        })
    except Exception as e:
        print(f"Whisper uyarısı, yedek zamanlamaya geçiliyor: {e}")

    aligned = align_script_to_whisper(script_text, raw_whisper, raw_dur)

    for w in aligned:
        w["start"] = (w["start"] / VOICE_SPEED) + VOICE_DELAY
        w["end"] = (w["end"] / VOICE_SPEED) + VOICE_DELAY

    # Açılış kancası 00:00'dan itibaren ekranda görünsün (boş kare kalmasın)
    if aligned:
        aligned[0]["start"] = 0.00

    print(
        "Senkronlanan kelimeler:",
        [(w["word"], round(w["start"], 2), round(w["end"], 2)) for w in aligned],
    )
    return aligned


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


def generate_ass(words: list[dict], out_path: Path, total_video_dur: float) -> None:
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,78,&H00FFFFFF,&H0000FFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,7,3,2,50,50,370,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    cur_len = 0

    for w in words:
        txt = w["word"]
        # Nefes boşluğu (>0.35s) varsa aynı blokta tutma (donma sıfırlanır)
        pause_gap = (w["start"] - cur[-1]["end"]) if cur else 0.0
        if cur and (pause_gap > 0.35 or len(cur) >= 3 or (cur_len + len(txt) > 19)):
            chunks.append(cur)
            cur = []
            cur_len = 0
        cur.append(w)
        cur_len += len(txt) + 1
        if txt[-1] in ".?!,":
            chunks.append(cur)
            cur = []
            cur_len = 0
    if cur:
        chunks.append(cur)

    # Tek kelime yetim kalmasını önle (örn: "WOULD YOU BUY" + "ONE?" -> "WOULD YOU" + "BUY ONE?")
    for idx in range(1, len(chunks)):
        if len(chunks[idx]) == 1 and len(chunks[idx - 1]) == 3:
            prev_last = chunks[idx - 1][-1]
            cur_first = chunks[idx][0]
            gap = cur_first["start"] - prev_last["end"]
            if prev_last["word"][-1] not in ".?!," and gap <= 0.35:
                moved = chunks[idx - 1].pop()
                chunks[idx].insert(0, moved)

    lines = [header]
    for c_idx, chunk in enumerate(chunks):
        is_last_chunk = c_idx == len(chunks) - 1
        next_chunk_start = chunks[c_idx + 1][0]["start"] if not is_last_chunk else None
        for i, active in enumerate(chunk):
            start = active["start"]
            if i + 1 < len(chunk):
                end = max(start + 0.06, chunk[i + 1]["start"])
            else:
                if is_last_chunk:
                    end = min(total_video_dur - 0.05, max(active["end"] + 0.35, start + 0.25))
                else:
                    end = active["end"] + 0.10
                    if next_chunk_start is not None:
                        end = min(end, max(start + 0.06, next_chunk_start))

            parts = []
            for j, item in enumerate(chunk):
                word_up = esc_ass(item["word"].upper())
                if j == i:
                    parts.append(
                        r"{\c&H00FFFF&\fscx108\fscy108}"
                        + word_up
                        + r"{\c&HFFFFFF&\fscx100\fscy100}"
                    )
                else:
                    parts.append(word_up)
            dialogue = " ".join(parts)
            lines.append(
                f"Dialogue: 0,{fmt_ass_time(start)},{fmt_ass_time(end)},Default,,0,0,0,,{dialogue}\n"
            )

    out_path.write_text("".join(lines), encoding="utf-8")
    print(f"Altyazı oluşturuldu ({len(chunks)} blok): {out_path}")


def build_video() -> None:
    images = find_numbered_images()
    voice = find_audio("voice") or find_audio("orta")
    if not voice:
        raise FileNotFoundError("voice.mp3 (veya orta.mp3) dosyası bulunamadı!")

    bgm = find_audio("bgm")
    sfx1, sfx2 = find_sfx_files(voice, bgm)

    print(f"Ses: {voice} | SFX1: {sfx1} | SFX2: {sfx2} | BGM: {bgm}")

    raw_voice_dur = get_audio_duration(voice)
    voice_dur = raw_voice_dur / VOICE_SPEED
    target_dur = VOICE_DELAY + voice_dur + 0.25
    n = len(images)

    fade = FADE_DUR if n > 1 else 0.0
    raw_clip_dur = (target_dur + (n - 1) * fade) / n
    frames_per_clip = max(30, int(round(raw_clip_dur * FPS)))
    clip_dur = frames_per_clip / FPS
    total_video_dur = n * clip_dur - (n - 1) * fade

    print(f"Fotoğraf: {n} | Ham Ses: {raw_voice_dur:.2f}s | Final Video: {total_video_dur:.2f}s")

    words = get_word_timestamps(voice, SCRIPT_TEXT, raw_voice_dur)
    generate_ass(words, SUBS_FILE, total_video_dur)

    cmd = ["ffmpeg", "-y"]
    for img in images:
        cmd += ["-i", str(img)]

    voice_idx = n
    cmd += ["-i", str(voice)]
    next_idx = voice_idx + 1

    sfx1_idx = None
    if sfx1:
        sfx1_idx = next_idx
        cmd += ["-i", str(sfx1)]
        next_idx += 1

    sfx2_mid_idx = None
    sfx2_end_idx = None
    if sfx2:
        if n >= 3:
            sfx2_mid_idx = next_idx
            cmd += ["-i", str(sfx2)]
            next_idx += 1
        sfx2_end_idx = next_idx
        cmd += ["-i", str(sfx2)]
        next_idx += 1

    bgm_idx = None
    if bgm:
        bgm_idx = next_idx
        cmd += ["-stream_loop", "-1", "-i", str(bgm)]
        next_idx += 1

    filters = []
    for i in range(n):
        mode = i % 4
        if mode == 0:
            zp = (
                f"zoompan=z='min(1.14,1+0.14*on/{frames_per_clip})'"
                f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            )
        elif mode == 1:
            zp = (
                f"zoompan=z='max(1.0,1.14-0.14*on/{frames_per_clip})'"
                f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            )
        elif mode == 2:
            zp = (
                f"zoompan=z='min(1.14,1+0.14*on/{frames_per_clip})'"
                f":x='(iw-iw/zoom)*(0.25+0.50*on/{frames_per_clip})':y='ih/2-(ih/zoom/2)'"
            )
        else:
            zp = (
                f"zoompan=z='min(1.14,1+0.14*on/{frames_per_clip})'"
                f":x='(iw-iw/zoom)*(0.75-0.50*on/{frames_per_clip})':y='ih/2-(ih/zoom/2)'"
            )

        filters.append(
            f"[{i}:v]scale=2160:3840:force_original_aspect_ratio=increase,"
            f"crop=2160:3840,{zp}:d={frames_per_clip}:s=1080x1920:fps={FPS},"
            f"eq=contrast=1.05:saturation=1.08,vignette=0.52,"
            f"setsar=1,format=yuv420p,fps={FPS},settb=AVTB,setpts=PTS-STARTPTS[v{i}]"
        )

    if n == 1:
        last_v = "v0"
    else:
        prev = "v0"
        for i in range(1, n):
