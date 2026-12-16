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

# 4 Sahnelik Dodge Viper RT/10 Senaryosu (assets içindeki dosya desenleriyle)
SCENES = [
    {
        "pattern": "Hailuo_Video_25D Japanese anime*",
        "text": "No ABS. No traction control. Just a massive V10 trying to kill you.",
    },
    {
        "pattern": "Hailuo_Video_25D cel-shaded*",
        "text": "In 1992, Dodge stuffed an 8-liter Lamborghini-tuned truck engine inside the Viper RT/10.",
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
# ===========================================


def find_asset(pattern: str) -> str:
    assets_dir = Path("assets")
    matches = sorted(assets_dir.glob(pattern))
    if not matches:
        existing = [p.name for p in assets_dir.iterdir()] if assets_dir.exists() else []
        raise FileNotFoundError(
            f"Eşleşen video bulunamadı: {pattern} | assets içindekiler: {existing}"
        )
    return str(matches[0])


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

    # API değişikliğinde WordBoundary boş gelirse süreyi kelimelere böl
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
    header = """[Script Info]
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
        
