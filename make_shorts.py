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
VOICE_SPEED = 1.04   # Adam'ın tok tonunu korur, videoyu ~20 sn bandında tutar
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


def align_script_to_whisper(script_text: str, raw_whisper: list[dict], total_dur: float) -> list[dict]:
    if not raw_whisper:
        return fallback_timestamps(script_text, total_dur)

    merged: list[dict] = []
    for w in raw_whisper:
        txt = w["word"].strip()
        if not txt:
            continue
        if merged and (txt.startswith("-") or txt.startswith("'") or not norm_token(txt)):
            merged[-1]["word"] += txt
            merged[-1]["end"] = max(merged[-1]["end"], w["end"])
        else:
            merged.append({"word": txt, "start": w["start"], "end": w["end"]})

    script_words = script_text.split()
    s_norms = [norm_token(w) for w in script_words]
    w_norms = [norm_token(w["word"]) for w in merged]

    sm = difflib.SequenceMatcher(None, s_norms, w_norms)
    aligned: list[dict] = []

    def distribute(words_slice: list[str], t0: float, t1: float) -> None:
        t0 = max(0.0, t0)
        t1 = max(t0 + 0.12 * len(words_slice), t1)
        weights = [max(1, len(norm_token(x))) for x in words_slice]
        w_sum = sum(weights)
        cur_t = t0
        for sw, wt in zip(words_slice, weights):
            d = (t1 - t0) * (wt / w_sum)
            aligned.append({"word": sw, "start": cur_t, "end": cur_t + d})
            cur_t += d

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for si, wi in zip(range(i1, i2), range(j1, j2)):
                aligned.append({
                    "word": script_words[si],
                    "start": merged[wi]["start"],
                    "end": merged[wi]["end"],
                })
        elif tag == "replace":
            t0 = merged[j1]["start"]
            t1 = merged[j2 - 1]["end"]
            distribute(script_words[i1:i2], t0, t1)
        elif tag == "delete":
            t0 = merged[j1 - 1]["end"] if j1 > 0 else 0.02
            t1 = merged[j1]["start"] if j1 < len(merged) else max(t0 + 0.30, total_dur - 0.1)
            distribute(script_words[i1:i2], t0, t1)

    if not aligned:
        return fallback_timestamps(script_text, total_dur)

    # Açılış kelimelerinin (ilk 3 kelime) kaybolmasını / sıkışmasını engelle
    if len(aligned) >= 4:
        hook_end = aligned[3]["start"]
        if aligned[0]["start"] > 0.45 or (aligned[2]["end"] - aligned[0]["start"]) < 0.40:
            span_end = max(0.95, hook_end)
            weights = [max(1, len(norm_token(aligned[k]["word"]))) for k in range(3)]
            w_sum = sum(weights)
            cur_t = 0.02
            for k in range(3):
                d = (span_end - 0.02) * (weights[k] / w_sum)
                aligned[k]["start"] = cur_t
                aligned[k]["end"] = cur_t + d
                cur_t += d

    # Zamanların ileri doğru akmasını garanti et
    for idx in range(1, len(aligned)):
        if aligned[idx]["start"] < aligned[idx - 1]["start"] + 0.05:
            aligned[idx]["start"] = max(aligned[idx - 1]["end"], aligned[idx - 1]["start"] + 0.08)
        if aligned[idx]["end"] <= aligned[idx]["start"] + 0.05:
            aligned[idx]["end"] = aligned[idx]["start"] + 0.10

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

        print("Ses analiz ediliyor (kelime bazlı senkron)...")
        model = WhisperModel("base.en", device="cpu", compute_type="int8")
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
                            "end": max(float(w.start) + 0.06, float(w.end)),
                        })
    except Exception as e:
        print(f"Whisper uyarısı, yedek zamanlamaya geçiliyor: {e}")

    aligned = align_script_to_whisper(script_text, raw_whisper, raw_dur)

    # Hızlandırma ve açılış egzoz gecikmesine göre zamanları ölçekle
    for w in aligned:
        w["start"] = (w["start"] / VOICE_SPEED) + VOICE_DELAY
        w["end"] = (w["end"] / VOICE_SPEED) + VOICE_DELAY

    # İlk kanca altyazısını 00:00'dan itibaren görünür tut (açılışta boş ekran olmasın)
    if aligned:
        aligned[0]["start"] = 0.00

    print("İlk 6 kelime zamanlaması:", [(w["word"], round(w["start"], 2), round(w["end"], 2)) for w in aligned[:6]])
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


def generate_ass(words: list[dict], out_path: Path) -> None:
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,82,&H00FFFFFF,&H0000FFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,7,3,2,60,60,370,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    cur_len = 0

    for w in words:
        txt = w["word"]
        if cur and (len(cur) >= 3 or (cur_len + len(txt) > 15)):
            chunks.append(cur)
            cur = []
            cur_len = 0
        cur.append(w)
        cur_len += len(txt) + 1
        if txt[-1] in ".?!":
            chunks.append(cur)
            cur = []
            cur_len = 0
    if cur:
        chunks.append(cur)

    lines = [header]
    for c_idx, chunk in enumerate(chunks):
        next_chunk_start = chunks[c_idx + 1][0]["start"] if c_idx + 1 < len(chunks) else None
        for i, active in enumerate(chunk):
            start = active["start"]
            if i + 1 < len(chunk):
                end = max(start + 0.06, chunk[i + 1]["start"])
            else:
                end = active["end"] + 0.08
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
    print(f"Altyazı oluşturuldu: {out_path}")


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
    generate_ass(words, SUBS_FILE)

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
            offset = i * (clip_dur - fade)
            out_lbl = f"xf{i}"
            filters.append(
                f"[{prev}][v{i}]xfade=transition=fade:duration={fade:.3f}:offset={offset:.3f}[{out_lbl}]"
            )
            prev = out_lbl
        last_v = prev

    filters.append(f"[{last_v}]ass={SUBS_FILE.name}[vout]")

    # Dış ses: 0.35s egzoz patlamasından hemen sonra tok şekilde girer
    voice_delay_ms = int(round(VOICE_DELAY * 1000))
    audio_labels = ["a_voice"]
    filters.append(
        f"[{voice_idx}:a]atempo={VOICE_SPEED:.3f},"
        f"aformat=sample_rates=44100:channel_layouts=stereo,"
        f"adelay={voice_delay_ms}|{voice_delay_ms},"
        f"volume=1.18,apad=whole_dur={total_video_dur:.3f}[a_voice]"
    )

    # 1. Egzoz (00:00): İlk 0.45 sn güçlü vurur, Adam girince yumuşakça alta iner
    if sfx1_idx is not None:
        sfx1_dur = min(2.6, get_audio_duration(sfx1))
        sfx1_st = min(0.45, max(0.10, sfx1_dur * 0.25))
        sfx1_fade = max(0.4, sfx1_dur - sfx1_st)
        filters.append(
            f"[{sfx1_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
            f"atrim=0:{sfx1_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={sfx1_st:.3f}:d={sfx1_fade:.3f}:curve=exp,"
            f"volume=0.78[a_sfx1]"
        )
        audio_labels.append("a_sfx1")

    # 2. Ara Devir (2. kare - kaputu açık RB26 motor): Alttan kısa, tok vurgu
    if sfx2_mid_idx is not None:
        scene2_start = max(0.0, clip_dur - fade)
        scene2_ms = int(round(scene2_start * 1000))
        mid_dur = min(2.0, get_audio_duration(sfx2))
        mid_fade = min(1.0, mid_dur * 0.55)
        mid_st = max(0.15, mid_dur - mid_fade)
        filters.append(
            f"[{sfx2_mid_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
            f"atrim=0:{mid_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=0.15,afade=t=out:st={mid_st:.3f}:d={mid_fade:.3f}:curve=exp,"
            f"adelay={scene2_ms}|{scene2_ms},volume=0.38[a_sfx2_mid]"
        )
        audio_labels.append("a_sfx2_mid")

    # 3. Final Egzoz (5. kare - gün batımı sahil yolu): Daha önde ve dolgun kapanış
    if sfx2_end_idx is not None:
        last_scene_start = max(0.0, (n - 1) * (clip_dur - fade))
        last_scene_ms = int(round(last_scene_start * 1000))
        rem_dur = max(0.8, total_video_dur - last_scene_start)
        end_dur = min(3.5, rem_dur, get_audio_duration(sfx2))
        end_fade = min(0.9, end_dur * 0.35)
        end_st = max(0.15, end_dur - end_fade)
        filters.append(
            f"[{sfx2_end_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
            f"atrim=0:{end_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=0.12,afade=t=out:st={end_st:.3f}:d={end_fade:.3f},"
            f"adelay={last_scene_ms}|{last_scene_ms},volume=0.68[a_sfx2_end]"
        )
        audio_labels.append("a_sfx2_end")

    if bgm_idx is not None:
        fade_out_start = max(0.0, total_video_dur - 1.2)
        filters.append(
            f"[{bgm_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
            f"atrim=0:{total_video_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={fade_out_start:.3f}:d=1.2,volume=0.10[a_bgm]"
        )
        audio_labels.append("a_bgm")

    if len(audio_labels) == 1:
        filters.append("[a_voice]alimiter=limit=0.95[aout]")
    else:
        mix_in = "".join(f"[{lbl}]" for lbl in audio_labels)
        filters.append(
            f"{mix_in}amix=inputs={len(audio_labels)}:duration=first:"
            f"dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
        )

    cmd += [
        "-filter_complex", ";".join(filters),
        "-map", "[vout]",
        "-map", "[aout]",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "19",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-t", f"{total_video_dur:.3f}",
        str(OUTPUT_FILE),
    ]

    print("Video render başlıyor...")
    subprocess.run(cmd, check=True)
    print(f"Tamamlandı! Çıktı: {OUTPUT_FILE}")


if __name__ == "__main__":
    build_video()
