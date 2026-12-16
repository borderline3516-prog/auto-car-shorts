import asyncio
import inspect
import os
import re
import subprocess
from pathlib import Path

import edge_tts

# ================= AYARLAR =================
OUTPUT_VIDEO = "final_shorts.mp4"
TMP_DIR = Path("tmp_build")
VOICE = "en-US-ChristopherNeural"   # Enerjik erkek İngilizce dış ses
VOICE_RATE = "+12%"                 # Shorts için seri tempo

# Üst HUD kartı (ekranın üst kısmında sabit görünür)
HUD_TITLE = "DODGE VIPER RT/10"
HUD_SUBTITLE = "8.0L V10  •  400 HP  •  NO ABS"

# Köşe filigran temizliği için hafif zoom (1.14 = kenarlardan ~%7 kırpar)
WATERMARK_ZOOM = 1.14

# Seslendirmede telaffuzu düzeltilecek kısaltmalar
PRONUNCIATION_MAP = {
    "RT/10": "R T Ten",
    "MK4": "Mark Four",
    "GT-R": "G T R",
    "2JZ": "Two J Z",
    "RX-7": "R X Seven",
}

# Ekrandaki sarı vurgulu altyazıda birleştirilip orijinal haline dönecek kelimeler
DISPLAY_MERGE_RULES = [
    (["r", "t", "ten"], "RT/10"),
    (["r-t", "ten"], "RT/10"),
    (["mark", "four"], "MK4"),
    (["g", "t", "r"], "GT-R"),
    (["two", "j", "z"], "2JZ"),
    (["r", "x", "seven"], "RX-7"),
]

# 4 Sahnelik Dodge Viper RT/10 Senaryosu
SCENES = [
    {
        "video": "assets/1.mp4",
        "text": "No ABS. No traction control. Just a massive V10 trying to kill you.",
    },
    {
        "video": "assets/2.mp4",
        "text": "In 1992, Dodge stuffed an 8-liter Lamborghini-tuned truck engine inside the Viper RT/10.",
    },
    {
        "video": "assets/3.mp4",
        "text": "400 horsepower, zero roof, and side exhausts so hot they literally burned your legs.",
    },
    {
        "video": "assets/4.mp4",
        "text": "It wasn't built to be safe. Could you actually survive driving one? Comment below!",
    },
]
# ===========================================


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
    return re.sub(r"^[^A-Za-z0-9-]+|[^A-Za-z0-9-]+$", "", word).lower()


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
            L = len(seq)
            if i + L <= n:
                chunk_clean = [clean_token(words[i + k]["text"]) for k in range(L)]
                if chunk_clean == seq:
                    punct = trailing_punct(words[i + L - 1]["text"])
                    merged.append(
                        {
                            "text": display_text + punct,
                            "start": words[i]["start"],
                            "end": words[i + L - 1]["end"],
                        }
                    )
                    i += L
                    matched = True
                    break
        if not matched:
            merged.append(words[i])
            i += 1
    return merged


async def generate_scene_tts(text: str, out_mp3: Path) -> list[dict]:
    tts_text = apply_pronunciation(text)
    kwargs = {"text": tts_text, "voice": VOICE, "rate": VOICE_RATE}

    # edge-tts 6.x ve 7.x uyumluluğu
    sig_params = inspect.signature(edge_tts.Communicate.__init__).parameters
    if "boundary" in sig_params:
        kwargs["boundary"] = "WordBoundary"

    communicate = edge_tts.Communicate(**kwargs)
    words = []

    with open(out_mp3, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 10_000_000
                duration = chunk["duration"] / 10_000_000
                words.append(
                    {
                        "text": chunk["text"],
                        "start": start,
                        "end": start + duration,
                    }
                )

    words = merge_display_words(words)

    # Herhangi bir API değişikliğinde boş kalırsa zamanı kelimelere eşit böl
    if not words:
        dur = get_duration(str(out_mp3))
        raw_words = text.split()
        step = dur / max(1, len(raw_words))
        for idx, w in enumerate(raw_words):
            words.append(
                {
                    "text": w,
                    "start": idx * step,
                    "end": (idx + 1) * step,
                }
            )
    return words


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


def build_ass_subtitles(
    all_words: list[dict], total_duration: float, out_ass: Path
) -> None:
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: HUDTitle,DejaVu Sans,52,&H0000D7FF,&H000000FF,&H00000000,&H99000000,-1,0,0,0,100,100,1,0,3,16,0,8,40,40,105,1
Style: HUDSub,DejaVu Sans,34,&H00FFFFFF,&H000000FF,&H00000000,&H99000000,-1,0,0,0,100,100,1,0,3,12,0,8,40,40,185,1
Style: Caption,DejaVu Sans,78,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,8,3,2,70,70,450,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]

    # Üst HUD kartını video boyunca sabitle
    end_all = fmt_ass_time(total_duration)
    lines.append(
        f"Dialogue: 0,0:00:00.00,{end_all},HUDTitle,,0,0,0,,{escape_ass(HUD_TITLE)}\n"
    )
    lines.append(
        f"Dialogue: 0,0:00:00.00,{end_all},HUDSub,,0,0,0,,{escape_ass(HUD_SUBTITLE)}\n"
    )

    # Kelimeleri 3'erli gruplar halinde sarı vurgulu olarak yaz
    group_size = 3
    for g_start in range(0, len(all_words), group_size):
        group = all_words[g_start : g_start + group_size]
        for active_idx, active_word in enumerate(group):
            t_start = active_word["start"]
            if active_idx + 1 < len(group):
                t_end = max(active_word["end"], group[active_idx + 1]["start"])
            else:
                t_end = active_word["end"] + 0.08

            if t_end <= t_start:
                t_end = t_start + 0.12

            parts = []
            for idx, w in enumerate(group):
                txt = escape_ass(w["text"].upper())
                if idx == active_idx:
                    # Parlak sarı + hafif büyüme vurgusu
                    parts.append(r"{\c&H0000FFFF&\fscx108\fscy108}" + txt)
                else:
                    parts.append(r"{\c&H00FFFFFF&\fscx100\fscy100}" + txt)

            line_text = " ".join(parts)
            lines.append(
                f"Dialogue: 1,{fmt_ass_time(t_start)},{fmt_ass_time(t_end)},Caption,,0,0,0,,{line_text}\n"
            )

    out_ass.write_text("".join(lines), encoding="utf-8")


def prepare_scene_video(
    input_video: str, target_dur: float, out_video: Path
) -> None:
    if not os.path.exists(input_video):
        raise FileNotFoundError(f"Video bulunamadı: {input_video}")

    src_dur = get_duration(input_video)

    # 9:16 (1080x1920) + kenar/filigran temizliği için merkezden yakınlaştırma
    zoom_w = int(round(1080 * WATERMARK_ZOOM / 2) * 2)
    zoom_h = int(round(1920 * WATERMARK_ZOOM / 2) * 2)

    vf_filters = [
        f"scale={zoom_w}:{zoom_h}:force_original_aspect_ratio=increase",
        "crop=1080:1920:(iw-1080)/2:(ih-1920)/2",
    ]

    # Dış ses klipten biraz uzunsa klibi yumuşakça uzat; kısaysa kes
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
            "-an",  # Orijinal video sesini tamamen sustur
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

    all_words = []
    video_parts = []
    audio_parts = []
    current_offset = 0.0

    for idx, scene in enumerate(SCENES, start=1):
        raw_mp3 = TMP_DIR / f"tts_{idx}.mp3"
        clean_wav = TMP_DIR / f"audio_{idx}.wav"
        clean_mp4 = TMP_DIR / f"video_{idx}.mp4"

        print(f"\n--- Sahne {idx} işleniyor ---")
        words = await generate_scene_tts(scene["text"], raw_mp3)

        # Sesi standart WAV'a çevir ve sahne sonuna 0.08s nefes payı ekle
        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(raw_mp3),
                "-af",
                "apad=pad_dur=0.08",
                "-ar",
                "44100",
                "-ac",
                "2",
                str(clean_wav),
            ]
        )

        scene_dur = get_duration(str(clean_wav))

        # Kelime zamanlarını toplam video zaman çizelgesine kaydır
        for w in words:
            all_words.append(
                {
                    "text": w["text"],
                    "start": w["start"] + current_offset,
                    "end": w["end"] + current_offset,
                }
            )

        prepare_scene_video(scene["video"], scene_dur, clean_mp4)

        video_parts.append(clean_mp4)
        audio_parts.append(clean_wav)
        current_offset += scene_dur

    # 1. Videoları (sessiz) birleştir
    v_list = TMP_DIR / "videos.txt"
    v_list.write_text(
        "\n".join(f"file '{p.name}'" for p in video_parts) + "\n", encoding="utf-8"
    )
    merged_video = TMP_DIR / "merged_video.mp4"
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(v_list),
            "-c",
            "copy",
            str(merged_video),
        ]
    )

    # 2. Dış sesleri birleştir
    a_list = TMP_DIR / "audios.txt"
    a_list.write_text(
        "\n".join(f"file '{p.name}'" for p in audio_parts) + "\n", encoding="utf-8"
    )
    merged_audio = TMP_DIR / "merged_audio.wav"
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(a_list),
            "-c",
            "copy",
            str(merged_audio),
        ]
    )

    # 3. ASS altyazı + üst HUD dosyasını oluştur
    ass_path = TMP_DIR / "subtitles.ass"
    build_ass_subtitles(all_words, current_offset, ass_path)

    # 4. Final render: sessiz birleşik video + dış ses + HUD & sarı vurgulu altyazı
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(merged_video),
            "-i",
            str(merged_audio),
            "-vf",
            f"ass={ass_path.as_posix()}",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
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
    )

    print(f"\nTAMAMLANDI! Final video hazır: {OUTPUT_VIDEO} ({current_offset:.2f} sn)")


if __name__ == "__main__":
    asyncio.run(main())
