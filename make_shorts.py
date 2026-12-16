import asyncio
import inspect
import os
import re
import subprocess
from pathlib import Path

import edge_tts

OUTPUT_VIDEO = "final_shorts.mp4"
TMP_DIR = Path("tmp_build")

# Birincil ses ve 1006/rate-limit durumunda devreye girecek yedek sesler
VOICE_CANDIDATES = [
    "en-US-SteffanNeural",
    "en-US-EricNeural",
    "en-US-ChristopherNeural",
    "en-US-GuyNeural",
]
VOICE_RATE = "+10%"

HUD_TITLE = "DODGE VIPER RT/10"
HUD_SUBTITLE = "8.0L V10  •  400 HP  •  NO ABS"
WATERMARK_ZOOM = 1.14

PRONUNCIATION_MAP = {
    "RT/10": "R T Ten",
    "V10": "V Ten",
    "MK4": "Mark Four",
    "GT-R": "G T R",
    "2JZ": "Two J Z",
    "RX-7": "R X Seven",
}

DISPLAY_MERGE_RULES = [
    (["r", "t", "ten"], "RT/10"),
    (["rt", "ten"], "RT/10"),
    (["v", "ten"], "V10"),
    (["mark", "four"], "MK4"),
    (["g", "t", "r"], "GT-R"),
    (["two", "j", "z"], "2JZ"),
    (["r", "x", "seven"], "RX-7"),
]

SCENES = [
    {
        "pattern": "Hailuo_Video_25D cel-shaded*",
        "text": "No ABS. No traction control. Just a massive V10 trying to kill you.",
    },
    {
        "pattern": "Hailuo_Video_25D Japanese ani*",
        "text": "In 1992, Dodge stuffed an 8-liter, Lamborghini-tuned truck engine inside the Viper RT/10.",
    },
    {
        "pattern": "PixVerse_V6_Image_Text_540P_25D_celshaded_Japa.mp4",
        "text": "400 horsepower, zero roof, and side exhausts so hot they literally burned your legs.",
    },
    {
        "pattern": "PixVerse_V6_Image_Text_540P_25D_celshaded_Japa (1).mp4",
        "text": "It wasn't built to be safe. Could you actually survive driving one? Comment below!",
    },
]


def find_asset(pattern: str) -> str:
    assets_dir = Path("assets")
    matches = sorted(assets_dir.glob(pattern))
    if not matches:
        existing = [p.name for p in assets_dir.iterdir()] if assets_dir.exists() else []
        raise FileNotFoundError(f"Eşleşen video yok: {pattern} | Mevcutlar: {existing}")
    return str(matches[0])


def find_optional_audio(names: list[str]) -> str | None:
    assets_dir = Path("assets")
    for name in names:
        candidate = assets_dir / name
        if candidate.exists():
            return str(candidate)
    return None


def run_cmd(cmd: list[str]) -> None:
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True)


def get_duration(file_path: str) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(file_path),
        ],
        text=True,
    ).strip()
    return float(out)


def apply_pronunciation(text: str) -> str:
    result = text
    for raw, spoken in PRONUNCIATION_MAP.items():
        result = re.sub(re.escape(raw), spoken, result, flags=re.IGNORECASE)
    return result


def clean_token(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def trailing_punct(word: str) -> str:
    m = re.search(r"([.,!?]+)$", word)
    return m.group(1) if m else ""


def merge_display_words(words: list[dict]) -> list[dict]:
    merged = []
    i = 0
    n = len(words)
    while i < n:
        matched = False
        for seq, display_text in DISPLAY_MERGE_RULES:
            length = len(seq)
            if i + length <= n:
                chunk_clean = [clean_token(words[i + k]["text"]) for k in range(length)]
                if chunk_clean == seq:
                    punct = trailing_punct(words[i + length - 1]["text"])
                    merged.append(
                        {
                            "text": display_text + punct,
                            "start": words[i]["start"],
                            "end": words[i + length - 1]["end"],
                        }
                    )
                    i += length
                    matched = True
                    break
        if not matched:
            merged.append(words[i])
            i += 1
    return merged


def attach_sentence_breaks(words: list[dict], original_text: str) -> list[dict]:
    orig_tokens = []
    for raw in original_text.split():
        ends_break = bool(re.search(r"[.,!?]$", raw))
        parts = [p for p in re.split(r"-", raw) if p]
        for i, part in enumerate(parts):
            orig_tokens.append(
                {
                    "clean": clean_token(part),
                    "break_after": ends_break and (i == len(parts) - 1),
                }
            )

    oi = 0
    for w in words:
        w_clean = clean_token(w["text"])
        w_last = clean_token(w["text"].split("-")[-1])
        w["break_after"] = bool(re.search(r"[.,!?]$", w["text"]))
        for look in range(oi, min(oi + 6, len(orig_tokens))):
            target = orig_tokens[look]["clean"]
            if target == w_clean or target == w_last:
                if orig_tokens[look]["break_after"]:
                    w["break_after"] = True
                oi = look + 1
                break
    return words


async def generate_scene_tts(text: str, out_mp3: Path, voice: str) -> list[dict]:
    tts_text = apply_pronunciation(text)
    sig_params = inspect.signature(edge_tts.Communicate.__init__).parameters
    last_err = None

    for attempt in range(1, 4):
        try:
            kwargs = {"text": tts_text, "voice": voice, "rate": VOICE_RATE}
            if "boundary" in sig_params:
                kwargs["boundary"] = "WordBoundary"

            communicate = edge_tts.Communicate(**kwargs)
            words = []
            audio_bytes = bytearray()

            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_bytes.extend(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    start = chunk["offset"] / 10_000_000
                    duration = chunk["duration"] / 10_000_000
                    words.append({"text": chunk["text"], "start": start, "end": start + duration})

            if not audio_bytes:
                raise RuntimeError(f"Boş ses döndü ({voice})")

            out_mp3.write_bytes(audio_bytes)
            words = merge_display_words(words)

            if not words:
                dur = get_duration(str(out_mp3))
                raw_words = text.split()
                step = dur / max(1, len(raw_words))
                for idx, w in enumerate(raw_words):
                    words.append({"text": w, "start": idx * step, "end": (idx + 1) * step})

            return attach_sentence_breaks(words, text)
        except Exception as err:
            last_err = err
            print(f"[Uyarı] {voice} deneme {attempt}/3 başarısız: {err}")
            await asyncio.sleep(1.5 * attempt)

    raise RuntimeError(f"{voice} 3 denemede de başarısız oldu: {last_err}")


async def build_all_tts() -> tuple[str, list[tuple[Path, list[dict]]]]:
    last_err = None
    for voice in VOICE_CANDIDATES:
        print(f"\n=== Ses deneniyor: {voice} ===")
        results = []
        try:
            for idx, scene in enumerate(SCENES, start=1):
                raw_mp3 = TMP_DIR / f"tts_{idx}.mp3"
                words = await generate_scene_tts(scene["text"], raw_mp3, voice)
                results.append((raw_mp3, words))
                await asyncio.sleep(0.6)
            return voice, results
        except Exception as err:
            last_err = err
            print(f"[Ses değişiyor] {voice} başarısız oldu, sıradaki sese geçiliyor: {err}")
    raise RuntimeError(f"Hiçbir ses üretilemedi: {last_err}")


def fmt_ass_time(seconds: float) -> str:
    total_cs = int(round(max(0.0, seconds) * 100))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def escape_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def group_scene_words(words: list[dict], max_words: int = 2, max_chars: int = 15) -> list[list[dict]]:
    chunks = []
    current = []
    current_chars = 0

    for w in words:
        w_text = w["text"].rstrip(".,!?")
        added_len = len(w_text) + (1 if current else 0)
        if current and (len(current) >= max_words or current_chars + added_len > max_chars):
            chunks.append(current)
            current = []
            current_chars = 0

        current.append(w)
        current_chars += len(w_text) + (1 if len(current) > 1 else 0)

        if w.get("break_after") or re.search(r"[.,!?]$", w["text"]):
            chunks.append(current)
            current = []
            current_chars = 0

    if current:
        chunks.append(current)
    return chunks


def build_ass_subtitles(scenes_words: list[list[dict]], total_duration: float, out_ass: Path) -> None:
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: HUDTitle,DejaVu Sans,52,&H0000D7FF,&H000000FF,&H00000000,&H99000000,-1,0,0,0,100,100,1,0,3,16,0,8,40,40,105,1\n"
        "Style: HUDSub,DejaVu Sans,34,&H00FFFFFF,&H000000FF,&H00000000,&H99000000,-1,0,0,0,100,100,1,0,3,12,0,8,40,40,185,1\n"
        "Style: Caption,DejaVu Sans,76,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,10,4,2,60,60,460,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = [header]
    end_all = fmt_ass_time(total_duration)
    lines.append(f"Dialogue: 0,0:00:00.00,{end_all},HUDTitle,,0,0,0,,{escape_ass(HUD_TITLE)}\n")
    lines.append(f"Dialogue: 0,0:00:00.00,{end_all},HUDSub,,0,0,0,,{escape_ass(HUD_SUBTITLE)}\n")

    all_chunks = []
    for scene_words in scenes_words:
        all_chunks.extend(group_scene_words(scene_words))

    for c_idx, group in enumerate(all_chunks):
        next_chunk_start = (
            all_chunks[c_idx + 1][0]["start"]
            if c_idx + 1 < len(all_chunks)
            else total_duration
        )
        for active_idx, active_word in enumerate(group):
            t_start = active_word["start"]
            if active_idx + 1 < len(group):
                t_end = group[active_idx + 1]["start"]
            else:
                t_end = min(active_word["end"] + 0.04, next_chunk_start - 0.01)

            if t_end <= t_start:
                t_end = min(t_start + 0.08, next_chunk_start)
            if t_end <= t_start:
                continue

            parts = []
            for idx, w in enumerate(group):
                clean_display = w["text"].rstrip(".,")
                txt = escape_ass(clean_display.upper())
                if idx == active_idx:
                    parts.append(r"{\c&H0000FFFF&\fscx110\fscy110}" + txt)
                else:
                    parts.append(r"{\c&H00FFFFFF&\fscx100\fscy100}" + txt)

            line_text = " ".join(parts)
            lines.append(
                f"Dialogue: 1,{fmt_ass_time(t_start)},{fmt_ass_time(t_end)},Caption,,0,0,0,,{line_text}\n"
            )

    out_ass.write_text("".join(lines), encoding="utf-8")


def prepare_scene_video(input_video: str, target_dur: float, out_video: Path) -> None:
    if not os.path.exists(input_video):
        raise FileNotFoundError(f"Video bulunamadı: {input_video}")

    src_dur = get_duration(input_video)
    zoom_w = int(round(1080 * WATERMARK_ZOOM / 2) * 2)
    zoom_h = int(round(1920 * WATERMARK_ZOOM / 2) * 2)

    vf_filters = [
        f"scale={zoom_w}:{zoom_h}:force_original_aspect_ratio=increase",
        "crop=1080:1920:(iw-1080)/2:(ih-1920)/2",
    ]
    if target_dur > src_dur:
        pts_factor = target_dur / src_dur
        vf_filters.append(f"setpts={pts_factor:.6f}*PTS")

    vf_filters.append("fps=30")
    vf_chain = ",".join(vf_filters)

    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-i",
            input_video,
            "-an",
            "-vf",
            vf_chain,
            "-t",
            f"{target_dur:.4f}",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            str(out_video),
        ]
    )


async def main() -> None:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    chosen_voice, tts_results = await build_all_tts()
    print(f"\nKullanılan ses: {chosen_voice}")

    scenes_words = []
    video_parts = []
    audio_parts = []
    current_offset = 0.0

    for idx, (scene, (raw_mp3, words)) in enumerate(zip(SCENES, tts_results), start=1):
        video_path = find_asset(scene["pattern"])
        clean_wav = TMP_DIR / f"audio_{idx}.wav"
        clean_mp4 = TMP_DIR / f"video_{idx}.mp4"

        print(f"\n--- Sahne {idx} işleniyor: {video_path} ---")
        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(raw_mp3),
                "-af",
                "apad=pad_dur=0.04",
                "-ar",
                "44100",
                "-ac",
                "2",
                str(clean_wav),
            ]
        )

        scene_dur = get_duration(str(clean_wav))
        shifted_words = [
            {
                "text": w["text"],
                "start": w["start"] + current_offset,
                "end": w["end"] + current_offset,
                "break_after": w.get("break_after", False),
            }
            for w in words
        ]
        scenes_words.append(shifted_words)

        prepare_scene_video(video_path, scene_dur, clean_mp4)
        video_parts.append(clean_mp4)
        audio_parts.append(clean_wav)
        current_offset += scene_dur

    v_list = TMP_DIR / "videos.txt"
    v_list.write_text("\n".join(f"file '{p.name}'" for p in video_parts) + "\n", encoding="utf-8")
    merged_video = TMP_DIR / "merged_video.mp4"
    run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(v_list), "-c", "copy", str(merged_video)])

    a_list = TMP_DIR / "audios.txt"
    a_list.write_text("\n".join(f"file '{p.name}'" for p in audio_parts) + "\n", encoding="utf-8")
    merged_audio = TMP_DIR / "merged_audio.wav"
    run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(a_list), "-c", "copy", str(merged_audio)])

    ass_path = TMP_DIR / "subtitles.ass"
    build_ass_subtitles(scenes_words, current_offset, ass_path)

    voice_chain = (
        "highpass=f=80,"
        "equalizer=f=180:t=q:w=1.2:g=2.5,"
        "equalizer=f=3200:t=q:w=1.5:g=1.5,"
        "acompressor=threshold=-18dB:ratio=3:attack=5:release=60,"
        "loudnorm=I=-14:TP=-1.5:LRA=9"
    )

    extra_inputs = []
    filter_parts = [f"[1:a]{voice_chain}[voice]"]
    mix_labels = ["[voice]"]
    input_idx = 2

    bgm_file = find_optional_audio(["bgm.mp3", "bgm.wav", "music.mp3", "music.wav"])
    if bgm_file:
        extra_inputs += ["-stream_loop", "-1", "-i", bgm_file]
        filter_parts.append(f"[{input_idx}:a]volume=0.14[bgm]")
        mix_labels.append("[bgm]")
        input_idx += 1

    exhaust_file = find_optional_audio(["exhaust.mp3", "exhaust.wav", "engine.mp3", "engine.wav"])
    if exhaust_file:
        extra_inputs += ["-stream_loop", "-1", "-i", exhaust_file]
        filter_parts.append(f"[{input_idx}:a]volume=0.25[exh]")
        mix_labels.append("[exh]")
        input_idx += 1

    final_cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(merged_video),
        "-i",
        str(merged_audio),
        *extra_inputs,
        "-vf",
        f"ass={ass_path.as_posix()}",
    ]

    if len(mix_labels) > 1:
        filter_complex = (
            ";".join(filter_parts)
            + f";{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
        )
        final_cmd += ["-filter_complex", filter_complex, "-map", "0:v:0", "-map", "[aout]"]
    else:
        final_cmd += ["-map", "0:v:0", "-map", "1:a:0", "-af", voice_chain]

    final_cmd += [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        OUTPUT_VIDEO,
    ]
    run_cmd(final_cmd)

    print(f"\nTAMAMLANDI! Final video hazır: {OUTPUT_VIDEO} ({current_offset:.2f} sn)")


if __name__ == "__main__":
    asyncio.run(main())
