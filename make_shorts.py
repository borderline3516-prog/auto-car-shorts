import asyncio
import json
import os
import random
import subprocess
import requests
import edge_tts

PEXELS_API_KEY = os.environ.get("PEXELS_API_KEY", "")
OUTPUT_FILE = "final_shorts.mp4"


def format_ass_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = int((seconds - int(seconds)) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


async def generate_tts_and_ass(text: str, voice: str, rate: str, audio_path: str, ass_path: str):
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    word_events = []

    with open(audio_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                start_sec = chunk["offset"] / 10_000_000
                dur_sec = chunk["duration"] / 10_000_000
                word_events.append({
                    "word": chunk["text"],
                    "start": start_sec,
                    "end": start_sec + dur_sec
                })

    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Liberation Sans,78,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,3,5,60,60,200,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    chunk_size = 3
    for i in range(0, len(word_events), chunk_size):
        group = word_events[i:i + chunk_size]
        start_t = format_ass_time(group[0]["start"])
        end_t = format_ass_time(group[-1]["end"] + 0.12)
        phrase = " ".join(w["word"].upper() for w in group)
        lines.append(f"Dialogue: 0,{start_t},{end_t},Default,,0,0,0,,{phrase}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(lines))


def get_audio_duration(audio_path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


def download_pexels_clips(queries: list, temp_dir: str) -> list:
    if not PEXELS_API_KEY:
        raise ValueError("PEXELS_API_KEY ortam değişkeni tanımlı değil!")

    headers = {"Authorization": PEXELS_API_KEY}
    downloaded = []
    idx = 0

    for query in queries:
        url = f"https://api.pexels.com/videos/search?query={requests.utils.quote(query)}&orientation=portrait&size=medium&per_page=5"
        resp = requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
        videos = resp.json().get("videos", [])
        random.shuffle(videos)

        for vid in videos[:2]:
            video_files = vid.get("video_files", [])
            best_file = None
            for vf in video_files:
                if vf.get("file_type") == "video/mp4" and vf.get("height", 0) >= 1280:
                    best_file = vf["link"]
                    break
            if not best_file and video_files:
                best_file = video_files[0]["link"]

            if best_file:
                clip_path = os.path.join(temp_dir, f"raw_{idx}.mp4")
                v_data = requests.get(best_file, timeout=30).content
                with open(clip_path, "wb") as f:
                    f.write(v_data)
                downloaded.append(clip_path)
                idx += 1

    if not downloaded:
        raise RuntimeError("Pexels'ten uygun video bulunamadı.")
    return downloaded


def build_video(clips: list, audio_path: str, ass_path: str, total_duration: float, temp_dir: str):
    clip_len = 3.0
    needed_segments = int(total_duration // clip_len) + 1
    normalized_segments = []

    for i in range(needed_segments):
        src = clips[i % len(clips)]
        seg_out = os.path.join(temp_dir, f"seg_{i}.mp4")
        vf_filter = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,eq=brightness=-0.04:contrast=1.08,fps=30"
        )
        cmd = [
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", src,
            "-t", str(clip_len),
            "-vf", vf_filter,
            "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "22",
            seg_out
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        normalized_segments.append(seg_out)

    concat_list = os.path.join(temp_dir, "concat.txt")
    with open(concat_list, "w", encoding="utf-8") as f:
        for seg in normalized_segments:
            f.write(f"file '{os.path.abspath(seg)}'\n")

    merged_video = os.path.join(temp_dir, "merged.mp4")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
        "-c", "copy", merged_video
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    ass_escaped = ass_path.replace("\\", "/").replace(":", "\\:")
    subprocess.run([
        "ffmpeg", "-y",
        "-i", merged_video,
        "-i", audio_path,
        "-vf", f"ass='{ass_escaped}'",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        OUTPUT_FILE
    ], check=True)


async def main():
    temp_dir = "temp_build"
    os.makedirs(temp_dir, exist_ok=True)

    with open("script_data.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    audio_path = os.path.join(temp_dir, "voice.mp3")
    ass_path = os.path.join(temp_dir, "subtitles.ass")

    print("1/3 Seslendirme ve otomatik altyazı üretiliyor...")
    await generate_tts_and_ass(
        data["narration"],
        data.get("voice", "en-US-ChristopherNeural"),
        data.get("rate", "+8%"),
        audio_path,
        ass_path
    )

    duration = get_audio_duration(audio_path)
    print(f"Ses süresi: {duration:.2f} saniye")

    print("2/3 Pexels'ten dikey araba videoları indiriliyor...")
    clips = download_pexels_clips(data["search_queries"], temp_dir)

    print("3/3 FFmpeg ile 9:16 Shorts render alınıyor...")
    build_video(clips, audio_path, ass_path, duration, temp_dir)
    print(f"Tamamlandı! Çıktı dosyası: {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
