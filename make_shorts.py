import asyncio
import inspect
import json
import os
import random
import subprocess
import requests
import edge_tts

OUTPUT_FILE = "final_shorts.mp4"
HEADERS = {
    "User-Agent": "AutoCarShortsBot/1.0 (https://github.com/borderline3516-prog/auto-car-shorts)"
}


def format_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = int((seconds - int(seconds)) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def get_audio_duration(audio_path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


async def generate_tts_and_ass(text: str, voice: str, rate: str, audio_path: str, ass_path: str):
    kwargs = {"rate": rate}
    if "boundary" in inspect.signature(edge_tts.Communicate.__init__).parameters:
        kwargs["boundary"] = "WordBoundary"

    communicate = edge_tts.Communicate(text, voice, **kwargs)
    word_events = []
    sentence_events = []

    with open(audio_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start_sec = chunk["offset"] / 10_000_000
                dur_sec = chunk["duration"] / 10_000_000
                word_events.append({
                    "word": chunk["text"],
                    "start": start_sec,
                    "end": start_sec + dur_sec
                })
            elif chunk["type"] == "SentenceBoundary":
                start_sec = chunk["offset"] / 10_000_000
                dur_sec = chunk["duration"] / 10_000_000
                sentence_events.append({
                    "text": chunk["text"],
                    "start": start_sec,
                    "end": start_sec + dur_sec
                })

    if not word_events and sentence_events:
        for se in sentence_events:
            words = se["text"].split()
            if not words:
                continue
            step = (se["end"] - se["start"]) / len(words)
            for idx, w in enumerate(words):
                w_start = se["start"] + idx * step
                word_events.append({"word": w, "start": w_start, "end": w_start + step})

    if not word_events:
        total_dur = get_audio_duration(audio_path)
        words = text.split()
        step = total_dur / max(len(words), 1)
        for idx, w in enumerate(words):
            word_events.append({"word": w, "start": idx * step, "end": (idx + 1) * step})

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
        phrase = " ".join(w["word"].upper() for w in group).replace("{", "").replace("}", "").replace("\n", " ")
        lines.append(f"Dialogue: 0,{start_t},{end_t},Default,,0,0,0,,{phrase}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(lines))


def search_wikimedia(query: str) -> list:
    url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": 6,
        "gsrlimit": 10,
        "prop": "imageinfo",
        "iiprop": "url|mime|size",
        "iiurlwidth": 1400,
        "format": "json"
    }
    resp = requests.get(url, params=params, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    pages = resp.json().get("query", {}).get("pages", {})
    results = []
    for page in pages.values():
        info_list = page.get("imageinfo", [])
        if not info_list:
            continue
        info = info_list[0]
        mime = info.get("mime", "")
        if mime in ("image/jpeg", "image/png") and info.get("width", 0) >= 600 and info.get("height", 0) >= 400:
            img_url = info.get("thumburl") or info.get("url")
            if img_url:
                results.append((img_url, ".png" if mime == "image/png" else ".jpg"))
    random.shuffle(results)
    return results


def download_wikimedia_images(queries: list, temp_dir: str) -> list:
    fallback_queries = [
        "Mazda 787B",
        "Wankel rotary engine",
        "Le Mans race car",
        "racing car engine"
    ]
    all_queries = list(queries) + fallback_queries
    downloaded = []
    seen_urls = set()
    idx = 0

    for query in all_queries:
        if len(downloaded) >= 8:
            break
        try:
            candidates = search_wikimedia(query)
        except Exception as e:
            print(f"Arama atlandı ({query}): {e}")
            continue

        added_from_query = 0
        for img_url, ext in candidates:
            if img_url in seen_urls or added_from_query >= 2 or len(downloaded) >= 8:
                continue
            try:
                r = requests.get(img_url, headers=HEADERS, timeout=25)
                if r.status_code == 200 and len(r.content) > 10_000:
                    img_path = os.path.join(temp_dir, f"img_{idx}{ext}")
                    with open(img_path, "wb") as f:
                        f.write(r.content)
                    downloaded.append(img_path)
                    seen_urls.add(img_url)
                    idx += 1
                    added_from_query += 1
            except Exception:
                continue

    if not downloaded:
        raise RuntimeError("Wikimedia'dan uygun görsel indirilemedi.")
    return downloaded


def build_video(images: list, audio_path: str, ass_path: str, total_duration: float, temp_dir: str):
    clip_len = 3.0
    fps = 30
    frames = int(clip_len * fps)
    needed_segments = int(total_duration // clip_len) + 1
    normalized_segments = []

    for i in range(needed_segments):
        src = images[i % len(images)]
        seg_out = os.path.join(temp_dir, f"seg_{i}.mp4")

        if i % 2 == 0:
            zoom_expr = "min(zoom+0.0015,1.15)"
        else:
            zoom_expr = "if(lte(on,1),1.14,max(zoom-0.0015,1.0))"

        vf_filter = (
            "scale=1600:2844:force_original_aspect_ratio=increase,"
            "crop=1600:2844,"
            f"zoompan=z='{zoom_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps={fps},"
            "eq=brightness=-0.04:contrast=1.08,format=yuv420p"
        )
        cmd = [
            "ffmpeg", "-y", "-i", src,
            "-vf", vf_filter,
            "-t", str(clip_len),
            "-c:v", "libx264", "-preset", "fast", "-crf", "22",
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
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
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

    print("2/3 Wikimedia'dan araba görselleri indiriliyor...")
    images = download_wikimedia_images(data.get("search_queries", []), temp_dir)
    print(f"İndirilen görsel sayısı: {len(images)}")

    print("3/3 FFmpeg ile 9:16 hareketli Shorts render alınıyor...")
    build_video(images, audio_path, ass_path, duration, temp_dir)
    print(f"Tamamlandı! Çıktı dosyası: {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())

 
