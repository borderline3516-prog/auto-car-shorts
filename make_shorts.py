import array
import asyncio
import base64
import inspect
import io
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import wave
import edge_tts
from PIL import Image, ImageDraw, ImageFont

OUTPUT_FILE = "final_shorts.mp4"
W, H = 1080, 1920
FPS = 24
SAMPLE_RATE = 44100
RESAMPLE_LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def ensure_hf_client():
    try:
        from huggingface_hub import InferenceClient
        return InferenceClient
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "huggingface_hub"])
        from huggingface_hub import InferenceClient
        return InferenceClient


def load_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


FONT_STAMP = load_font(78)
FONT_TITLE = load_font(44)
FONT_SUB = load_font(28)
FONT_TAG = load_font(24)
FONT_RPM = load_font(25)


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


def build_fallback_script(car_name: str, rival_car: str, custom_narration: str) -> dict:
    narration = custom_narration.strip() or (
        f"They called the {car_name} too wild for the street. "
        f"Under the hood sat a brutal race-bred engine with zero electronic help. "
        f"One slip at full throttle sent the rear tires straight into smoke. "
        f"{car_name} or {rival_car}—which legend wins?"
    )
    return {
        "voice": "en-US-ChristopherNeural",
        "rate": "+12%",
        "narration": narration,
        "scenes": [
            {
                "start": 0.0,
                "type": "chase",
                "sfx": "whoosh",
                "shake": False,
                "tag": "STREET ICON",
                "title": car_name.upper()[:20],
                "subtitle": "Built Without Limits",
                "accent": [244, 63, 94],
                "prompt": f"2.5D anime automotive illustration in Initial D style, {car_name} drifting aggressively on a sunset highway, small cute white 2D stick-figure mascot wearing a flowing red scarf standing near the rear spoiler pointing forward, clean open sunset sky at top 40 percent for subtitles, no text"
            },
            {
                "trigger_word": "hood",
                "type": "engine",
                "sfx": "slam",
                "shake": True,
                "tag": "PURE ENGINEERING",
                "title": "RACE-BRED HEART",
                "subtitle": "Raw Mechanical Grip",
                "accent": [56, 189, 248],
                "prompt": f"2.5D anime automotive technical illustration at dusk, {car_name} with glowing electric-blue X-ray cutaway hood revealing a detailed high-performance engine inside, small cute white 2D stick-figure mascot with red scarf standing beside the front fender pointing at the engine, clean dark sky at top 40 percent, no text"
            },
            {
                "trigger_word": "throttle",
                "type": "dyno",
                "sfx": "dyno",
                "shake": True,
                "gauge_max": 8500,
                "gauge_unit": "RPM",
                "tag": "FULL SEND",
                "title": "DYNO SCREAM",
                "subtitle": "Flame-Spitting Exhaust",
                "accent": [251, 146, 60],
                "prompt": f"2.5D anime automotive illustration inside a dark tuning dyno garage at night, rear three-quarter view of {car_name} strapped on dyno rollers shooting orange and blue flames from exhaust pipes, small cute white 2D stick-figure mascot with red scarf cheering beside the car, clean dark upper wall at top 45 percent, no text, no gauges"
            },
            {
                "trigger_word": "wins",
                "lead_in": 0.45,
                "type": "impact",
                "sfx": "slam",
                "shake": True,
                "stamp": "LEGEND!",
                "tag": "HEAD TO HEAD",
                "title": "WHICH ONE WINS?",
                "subtitle": "Drop Your Vote in Comments!",
                "accent": [52, 211, 153],
                "prompt": f"2.5D anime automotive illustration, dramatic low-angle night shot of {car_name} launching on wet asphalt surrounded by red and blue anime energy streaks, small cute white 2D stick-figure mascot with red scarf raising both fists in victory beside the car, clean dark night sky at top 45 percent, no text"
            }
        ]
    }


def generate_auto_script(car_name: str, rival_car: str, custom_narration: str, api_key: str) -> dict:
    if not api_key:
        return build_fallback_script(car_name, rival_car, custom_narration)

    instruction = f"""
Create a tight 17-to-19 second viral YouTube Shorts script for the automotive channel "Gearhead Snapshots".
Car: {car_name}
Rival Car: {rival_car}
{"Use this exact narration text: " + custom_narration if custom_narration.strip() else "Write a punchy 4-sentence English hook narration (42 to 50 words total) about why this car was banned, feared, or legendary, ending with '" + car_name + " or " + rival_car + "—which legend wins?'"}

Rules:
- In narration, spell abbreviations phonetically with hyphens so TTS reads them smoothly: "V-ten", "V-eight", "R-P-M", "A-B-S", "G-T-R", "R-thirty-four", "RX-seven".
- Return ONLY valid JSON with keys: "voice", "rate", "narration", "scenes" (exactly 4 scenes).
- Scene types in order: 1="chase", 2="engine", 3="dyno", 4="impact".
- Each scene object must have:
  - "start" (0.0 for scene 1)
  - "trigger_word" (single lowercase word from narration where scene 2, 3, 4 should start)
  - "type" ("chase" | "engine" | "dyno" | "impact")
  - "sfx" ("whoosh" | "turbo" | "dyno" | "slam")
  - "shake" (boolean)
  - "tag" (max 18 chars uppercase)
  - "title" (max 18 chars uppercase)
  - "subtitle" (max 28 chars)
  - "accent" (RGB list like [244, 63, 94])
  - "gauge_max" (integer real redline RPM for scene 3, e.g. 6200 or 8500)
  - "stamp" (short uppercase stamp for scene 4 like "BEAST!" or "LEGEND!")
  - "prompt" (detailed 2.5D Initial-D anime illustration prompt in 9:16 vertical framing, explicitly keeping the top 40% clean dark/open sky for subtitles, no text/gauges in image, and including the channel mascot: "small cute white 2D stick-figure mascot wearing a flowing red scarf")
"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": instruction}]}],
        "generationConfig": {"responseMimeType": "application/json"}
    }
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": BROWSER_UA},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        raw_text = body["candidates"][0]["content"]["parts"][0]["text"].strip()
        raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text)
        parsed = json.loads(raw_text)
        if isinstance(parsed.get("scenes"), list) and len(parsed["scenes"]) >= 4 and parsed.get("narration"):
            parsed.setdefault("voice", "en-US-ChristopherNeural")
            parsed.setdefault("rate", "+12%")
            print(f"Gemini senaryoyu otomatik oluşturdu: {car_name}")
            return parsed
    except Exception as exc:
        print(f"Otomatik senaryo uyarısı, yedek şablon kullanılıyor: {exc}")

    return build_fallback_script(car_name, rival_car, custom_narration)


def fit_pil_image(img: Image.Image) -> Image.Image:
    img = img.convert("RGBA")
    src_w, src_h = img.size
    scale = max(W / src_w, H / src_h)
    new_w, new_h = int(round(src_w * scale)), int(round(src_h * scale))
    img = img.resize((new_w, new_h), RESAMPLE_LANCZOS)
    left = (new_w - W) // 2
    top = (new_h - H) // 2
    return img.crop((left, top, left + W, top + H))


def load_and_fit_image(path: str) -> Image.Image:
    return fit_pil_image(Image.open(path))


def natural_sort_key(text: str):
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def try_gemini_image(prompt: str, api_key: str, ref_b64: str | None = None) -> Image.Image | None:
    if not api_key or not api_key.startswith("AIza"):
        return None

    for model_name in ("gemini-2.5-flash-image", "gemini-2.0-flash-exp-image-generation"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
        parts = []
        if ref_b64:
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": ref_b64}})
            parts.append({
                "text": (
                    "Keep the exact same car model, paint color, and the same small cute white 2D stick-figure mascot "
                    "wearing a red scarf from the reference image. " + prompt
                )
            })
        else:
            parts.append({"text": prompt})

        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {
                "responseModalities": ["IMAGE"],
                "imageConfig": {"aspectRatio": "9:16"}
            }
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": BROWSER_UA},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            for cand in body.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        img = Image.open(io.BytesIO(base64.b64decode(inline["data"])))
                        img.load()
                        print(f"Google AI Studio ({model_name}) başarılı.")
                        return img
        except Exception as exc:
            print(f"Gemini ({model_name}) atlandı: {exc}")
    return None


def try_huggingface_image(prompt: str, hf_token: str) -> Image.Image | None:
    if not hf_token:
        return None
    InferenceClient = ensure_hf_client()
    for model_id in ("black-forest-labs/FLUX.1-schnell", "stabilityai/stable-diffusion-xl-base-1.0"):
        try:
            client = InferenceClient(token=hf_token)
            raw_img = client.text_to_image(prompt, model=model_id, width=768, height=1344)
            if raw_img and raw_img.size[0] >= 256:
                print(f"Hugging Face ({model_id}) başarılı.")
                return raw_img
        except Exception as exc:
            print(f"HF ({model_id}) atlandı: {exc}")
    return None


def try_aihorde_image(prompt: str, scene_idx: int) -> Image.Image | None:
    submit_url = "https://aihorde.net/api/v2/generate/async"
    headers = {
        "apikey": "0000000000",
        "Content-Type": "application/json",
        "Client-Agent": "GearheadSnapshots:1.0:github",
        "User-Agent": BROWSER_UA,
        "Accept": "application/json"
    }
    payload = {
        "prompt": prompt,
        "params": {
            "width": 576,
            "height": 1024,
            "steps": 20,
            "cfg_scale": 7.0,
            "sampler_name": "k_euler_a",
            "seed": str(101 + scene_idx * 41)
        },
        "nsfw": False,
        "censor_nsfw": True,
        "r2": True
    }
    try:
        req = urllib.request.Request(
            submit_url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            job = json.loads(resp.read().decode("utf-8"))
        job_id = job.get("id")
        if not job_id:
            return None

        print(f"AI Horde kuyruğuna alındı (Sahne {scene_idx + 1}, ID: {job_id})...")
        for _ in range(40):
            time.sleep(3)
            chk_req = urllib.request.Request(
                f"https://aihorde.net/api/v2/generate/check/{job_id}",
                headers=headers
            )
            with urllib.request.urlopen(chk_req, timeout=20) as cresp:
                status = json.loads(cresp.read().decode("utf-8"))
            if status.get("done"):
                st_req = urllib.request.Request(
                    f"https://aihorde.net/api/v2/generate/status/{job_id}",
                    headers=headers
                )
                with urllib.request.urlopen(st_req, timeout=25) as sresp:
                    full_st = json.loads(sresp.read().decode("utf-8"))
                gens = full_st.get("generations", [])
                if gens and gens[0].get("img"):
                    img_ref = gens[0]["img"]
                    if img_ref.startswith("http"):
                        ireq = urllib.request.Request(img_ref, headers={"User-Agent": BROWSER_UA})
                        with urllib.request.urlopen(ireq, timeout=45) as iresp:
                            img = Image.open(io.BytesIO(iresp.read()))
                    else:
                        img = Image.open(io.BytesIO(base64.b64decode(img_ref)))
                    img.load()
                    print(f"AI Horde Sahne {scene_idx + 1} başarılı.")
                    return img
                break
    except Exception as exc:
        print(f"AI Horde uyarısı: {exc}")
    return None


def try_pollinations_image(prompt: str, scene_idx: int) -> Image.Image | None:
    encoded = urllib.parse.quote(prompt[:420], safe="")
    url = (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width=768&height=1344&nologo=true&seed={202 + scene_idx * 37}"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
        with urllib.request.urlopen(req, timeout=45) as resp:
            img = Image.open(io.BytesIO(resp.read()))
            img.load()
        if img.size[0] >= 256:
            print(f"Pollinations Sahne {scene_idx + 1} başarılı.")
            return img
    except Exception as exc:
        print(f"Pollinations uyarısı: {exc}")
    return None


def render_procedural_anime_fallback(scene: dict, scene_idx: int) -> Image.Image:
    """Tüm dış servisler meşgul olursa kırmızı X yerine 2.5D anime + maskot sahnesi çizer."""
    img = Image.new("RGBA", (W, H), (10, 14, 28, 255))
    draw = ImageDraw.Draw(img)

    palettes = [
        ((18, 12, 38), (110, 32, 72), (244, 63, 94)),
        ((8, 20, 42), (16, 78, 118), (56, 189, 248)),
        ((24, 14, 22), (138, 48, 24), (251, 146, 60)),
        ((10, 24, 34), (20, 105, 88), (52, 211, 153)),
    ]
    top_c, hor_c, glow_c = palettes[scene_idx % len(palettes)]

    # Gökyüzü gradyanı
    for y in range(0, 1120, 4):
        p = y / 1120.0
        r = int(top_c[0] + (hor_c[0] - top_c[0]) * p)
        g = int(top_c[1] + (hor_c[1] - top_c[1]) * p)
        b = int(top_c[2] + (hor_c[2] - top_c[2]) * p)
        draw.rectangle([0, y, W, y + 4], fill=(r, g, b, 255))

    # Ufuk çizgisi & asfalt
    draw.rectangle([0, 1120, W, H], fill=(16, 20, 32, 255))
    draw.line([(0, 1120), (W, 1120)], fill=(glow_c[0], glow_c[1], glow_c[2], 255), width=6)

    # Perspektif yol çizgileri
    for offset in (-520, -260, 0, 260, 520):
        draw.line([(W // 2 + offset // 5, 1120), (W // 2 + offset, H)], fill=(glow_c[0], glow_c[1], glow_c[2], 95), width=3)

    # 2.5D Spor Araba Silüeti
    cx, cy = 470, 1340
    draw.ellipse([cx - 310, cy + 55, cx + 310, cy + 125], fill=(0, 0, 0, 190))
    body_pts = [
        (cx - 280, cy + 65), (cx - 295, cy + 10), (cx - 180, cy - 25),
        (cx - 75, cy - 95), (cx + 95, cy - 95), (cx + 215, cy - 20),
        (cx + 295, cy + 5), (cx + 285, cy + 65)
    ]
    draw.polygon(body_pts, fill=(26, 32, 52, 255), outline=(glow_c[0], glow_c[1], glow_c[2], 255))
    # Arka kanat
    draw.polygon([(cx - 290, cy - 15), (cx - 315, cy - 68), (cx - 245, cy - 68), (cx - 255, cy - 15)], fill=glow_c + (255,))
    # Jantlar
    for wx in (cx - 175, cx + 175):
        draw.ellipse([wx - 58, cy + 12, wx + 58, cy + 128], fill=(12, 16, 26, 255), outline=(230, 240, 255, 255), width=6)
        draw.ellipse([wx - 24, cy + 46, wx + 24, cy + 94], fill=glow_c + (255,))
    # Far / egzoz alevi
    draw.ellipse([cx + 230, cy - 8, cx + 285, cy + 20], fill=(255, 245, 180, 255))
    if scene.get("type") == "dyno":
        draw.polygon([(cx - 295, cy + 35), (cx - 430, cy + 10), (cx - 410, cy + 55)], fill=(255, 140, 30, 235))

    # Kırmızı Atkılı Beyaz Çöp Adam Maskot (Gearhead Snapshots imzası)
    mx, my = 845, 1290
    # Kafa & gövde
    draw.ellipse([mx - 28, my - 115, mx + 28, my - 59], fill=(255, 255, 255, 255), outline=(15, 20, 35, 255), width=4)
    draw.line([(mx, my - 59), (mx, my + 28)], fill=(255, 255, 255, 255), width=10)
    # Kollar & bacaklar
    draw.line([(mx, my - 35), (mx - 48, my - 72)], fill=(255, 255, 255, 255), width=9)
    draw.line([(mx, my - 35), (mx + 42, my + 5)], fill=(255, 255, 255, 255), width=9)
    draw.line([(mx, my + 28), (mx - 32, my + 102)], fill=(255, 255, 255, 255), width=10)
    draw.line([(mx, my + 28), (mx + 32, my + 102)], fill=(255, 255, 255, 255), width=10)
    # Kırmızı ayakkabılar
    draw.rounded_rectangle([mx - 52, my + 94, mx - 16, my + 114], radius=6, fill=(239, 68, 68, 255))
    draw.rounded_rectangle([mx + 16, my + 94, mx + 52, my + 114], radius=6, fill=(239, 68, 68, 255))
    # Dalgalanan kırmızı atkı
    draw.rounded_rectangle([mx - 24, my - 62, mx + 24, my - 44], radius=6, fill=(239, 68, 68, 255))
    draw.polygon([(mx + 18, my - 56), (mx + 95, my - 78), (mx + 88, my - 48), (mx + 18, my - 44)], fill=(239, 68, 68, 255))

    return img


def generate_ai_scene_image(prompt: str, scene: dict, scene_idx: int, temp_dir: str, ref_b64: str | None) -> tuple[Image.Image, str | None]:
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    hf_token = os.environ.get("HF_TOKEN", "").strip()
    print(f"Sahne {scene_idx + 1} çiziliyor...")

    raw_img = try_gemini_image(prompt, gemini_key, ref_b64)
    if raw_img is None:
        raw_img = try_huggingface_image(prompt, hf_token)
    if raw_img is None:
        raw_img = try_aihorde_image(prompt, scene_idx)
    if raw_img is None:
        raw_img = try_pollinations_image(prompt, scene_idx)
    if raw_img is None:
        print(f"Sahne {scene_idx + 1} için dahili 2.5D anime sahnesi oluşturuldu.")
        raw_img = render_procedural_anime_fallback(scene, scene_idx)

    save_path = os.path.join(temp_dir, f"ai_scene_{scene_idx + 1}.png")
    raw_img.save(save_path)

    if ref_b64 is None:
        buf = io.BytesIO()
        raw_img.convert("RGB").resize((576, 1024), RESAMPLE_LANCZOS).save(buf, format="JPEG", quality=85)
        ref_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    return fit_pil_image(raw_img), ref_b64


def prepare_scene_images(scenes: list, temp_dir: str):
    valid_exts = (".jpg", ".jpeg", ".png", ".webp")
    search_folders = ["assets"] if os.path.isdir("assets") else ["."]
    all_files = []

    for folder in search_folders:
        for fname in sorted(os.listdir(folder), key=natural_sort_key):
            if fname.lower().endswith(valid_exts) and not fname.startswith("final_"):
                all_files.append(os.path.join(folder, fname))

    used_paths = set()
    ref_b64 = None
    for idx, sc in enumerate(scenes):
        target_num = str(idx + 1)
        chosen_path = None

        for p in all_files:
            if p in used_paths:
                continue
            stem = os.path.splitext(os.path.basename(p))[0].lower()
            if stem in (target_num, f"scene_{target_num}", f"scene{target_num}", f"sahne_{target_num}"):
                chosen_path = p
                break

        if chosen_path is None:
            for p in all_files:
                if p not in used_paths:
                    chosen_path = p
                    break

        if chosen_path is not None:
            used_paths.add(chosen_path)
            print(f"Sahne {idx + 1} manuel görselden yüklendi -> {chosen_path}")
            sc["_bg_img"] = load_and_fit_image(chosen_path)
        else:
            img, ref_b64 = generate_ai_scene_image(sc.get("prompt", ""), sc, idx, temp_dir, ref_b64)
            sc["_bg_img"] = img


def normalize_word_events(word_events: list) -> list:
    pair_map = {
        ("rx", "seven"): "RX-7",
        ("v", "ten"): "V10",
        ("v", "eight"): "V8",
        ("v", "twelve"): "V12",
        ("r", "thirty-four"): "R34",
        ("r", "thirty-two"): "R32",
    }
    single_map = {
        "r-p-m": "RPM",
        "a-b-s": "ABS",
        "g-t-r": "GT-R",
        "h-p": "HP",
        "m-p-h": "MPH",
        "v-ten": "V10",
        "v-eight": "V8",
        "v-twelve": "V12",
        "rx-seven": "RX-7",
        "r-thirty-four": "R34",
        "r-thirty-two": "R32",
    }

    merged = []
    i = 0
    while i < len(word_events):
        cur = dict(word_events[i])
        raw_cur = cur["word"].strip()
        w_low = re.sub(r"[^a-z0-9\-]", "", raw_cur.lower())

        if i + 1 < len(word_events):
            nxt = word_events[i + 1]
            raw_nxt = nxt["word"].strip()
            nxt_low = re.sub(r"[^a-z0-9\-]", "", raw_nxt.lower())
            if (w_low, nxt_low) in pair_map:
                punct = re.sub(r"[A-Za-z0-9\-]", "", raw_nxt)
                cur["word"] = pair_map[(w_low, nxt_low)] + punct
                cur["end"] = nxt["end"]
                merged.append(cur)
                i += 2
                continue

        if w_low in single_map:
            punct = re.sub(r"[A-Za-z0-9\-]", "", raw_cur)
            cur["word"] = single_map[w_low] + punct

        merged.append(cur)
        i += 1
    return merged


def build_clean_subtitle_groups(word_events: list, max_chars: int = 18) -> list:
    groups = []
    current = []

    for ev in word_events:
        w_clean = ev["word"].strip()
        if not w_clean:
            continue

        if not current:
            current.append(ev)
        else:
            candidate_text = " ".join(x["word"].strip() for x in current) + " " + w_clean
            prev_ev = current[-1]
            pause_gap = ev["start"] - prev_ev["end"]
            prev_has_punct = prev_ev["word"].strip().endswith((".", ",", "!", "?", ";", ":"))

            if len(candidate_text) > max_chars or len(current) >= 3 or prev_has_punct or pause_gap >= 0.15:
                groups.append(current)
                current = [ev]
            else:
                current.append(ev)

    if current:
        groups.append(current)

    return groups


async def generate_tts_and_ass(text: str, voice: str, rate: str, audio_path: str, ass_path: str) -> list:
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

    word_events = normalize_word_events(word_events)

    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Liberation Sans,66,&H00FFFFFF,&H0000D7FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,5,2,8,50,50,145,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    groups = build_clean_subtitle_groups(word_events, max_chars=18)
    lines = []

    for i, group in enumerate(groups):
        group_start = group[0]["start"]
        raw_group_end = group[-1]["end"] + 0.08
        if i + 1 < len(groups):
            next_start = groups[i + 1][0]["start"]
            group_end = max(group_start + 0.08, min(raw_group_end, next_start - 0.01))
        else:
            group_end = raw_group_end

        clean_words = [re.sub(r"[{}]", "", w["word"].strip().upper()) for w in group]

        for w_idx, w_ev in enumerate(group):
            seg_start = group_start if w_idx == 0 else w_ev["start"]
            if w_idx + 1 < len(group):
                seg_end = max(seg_start + 0.04, group[w_idx + 1]["start"])
            else:
                seg_end = max(seg_start + 0.05, group_end)

            styled_tokens = []
            for k, tok in enumerate(clean_words):
                if k == w_idx:
                    styled_tokens.append(r"{\c&H0000D7FF&}" + tok + r"{\c&H00FFFFFF&}")
                else:
                    styled_tokens.append(tok)

            phrase = " ".join(styled_tokens).replace("\n", " ")
            lines.append(f"Dialogue: 0,{format_ass_time(seg_start)},{format_ass_time(seg_end)},Default,,0,0,0,,{phrase}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(lines))

    return word_events


def resolve_scene_timings(scenes: list, word_events: list, total_duration: float) -> list:
    if not scenes:
        return [{"type": "chase", "start": 0.0, "end": total_duration + 0.25}]

    resolved = [dict(sc) for sc in scenes]
    resolved[0]["start"] = float(resolved[0].get("start", 0.0))

    for i in range(1, len(resolved)):
        sc = resolved[i]
        trig = sc.get("trigger_word", "").strip().lower()
        lead_in = float(sc.get("lead_in", 0.14))
        min_start = resolved[i - 1]["start"] + 1.4
        matched_time = None

        if trig and word_events:
            for ev in word_events:
                if ev["start"] < min_start:
                    continue
                clean_w = re.sub(r"[^a-z0-9\-]", "", ev["word"].lower())
                if trig in clean_w or clean_w == trig:
                    matched_time = max(min_start, ev["start"] - lead_in)
                    break

        if matched_time is not None:
            sc["start"] = matched_time
        else:
            default_t = (total_duration / len(resolved)) * i
            sc["start"] = max(min_start, float(sc.get("start", default_t)))

    for i in range(len(resolved) - 1):
        resolved[i]["end"] = resolved[i + 1]["start"]
    resolved[-1]["end"] = total_duration + 0.25

    return resolved


def generate_sfx_track(sfx_path: str, total_duration: float, scenes: list):
    num_samples = int(total_duration * SAMPLE_RATE) + SAMPLE_RATE
    buf = array.array("h", [0] * num_samples)
    rng = random.Random(42)

    for i in range(num_samples):
        t_sec = i / SAMPLE_RATE
        rpm_mod = 1.0 + 0.08 * math.sin(2.0 * math.pi * 0.45 * t_sec)
        hum = (
            math.sin(2.0 * math.pi * 54.0 * rpm_mod * t_sec) * 0.65
            + math.sin(2.0 * math.pi * 108.0 * rpm_mod * t_sec) * 0.35
        )
        env_all = min(1.0, t_sec / 0.25) * min(1.0, max(0.0, (total_duration - t_sec) / 0.25))
        buf[i] = int(hum * env_all * 0.075 * 32767)

    def add_sample(idx: int, val: float):
        if 0 <= idx < num_samples:
            mixed = buf[idx] + int(val * 32767)
            buf[idx] = max(-32767, min(32767, mixed))

    def trigger_whoosh(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        length = int(0.30 * SAMPLE_RATE)
        lp = 0.0
        for i in range(length):
            p = i / length
            env = math.sin(p * math.pi) ** 1.4
            alpha = 0.04 + 0.28 * math.sin(p * math.pi)
            noise = rng.uniform(-1.0, 1.0)
            lp = lp + alpha * (noise - lp)
            add_sample(s0 + i, lp * env * 0.52)

    def trigger_turbo(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        spool_len = int(0.45 * SAMPLE_RATE)
        phase = 0.0
        for i in range(spool_len):
            p = i / spool_len
            freq = 1250.0 + 3100.0 * (p ** 1.3)
            phase += 2.0 * math.pi * freq / SAMPLE_RATE
            env = (p ** 0.8) * (1.0 - max(0.0, (p - 0.85) / 0.15))
            add_sample(s0 + i, math.sin(phase) * env * 0.22)

        bov_start = s0 + spool_len - int(0.04 * SAMPLE_RATE)
        bov_len = int(0.28 * SAMPLE_RATE)
        for i in range(bov_len):
            p = i / bov_len
            env = math.exp(-p * 6.5) * math.sin(min(1.0, p * 12.0) * math.pi * 0.5)
            flutter = 0.65 + 0.35 * math.sin(2.0 * math.pi * 40.0 * (i / SAMPLE_RATE))
            noise = rng.uniform(-1.0, 1.0)
            add_sample(bov_start + i, noise * env * flutter * 0.52)

    def trigger_dyno(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        rev_len = int(0.95 * SAMPLE_RATE)
        phase = 0.0
        for i in range(rev_len):
            p = i / rev_len
            freq = 110.0 + 320.0 * (p ** 1.2)
            phase += 2.0 * math.pi * freq / SAMPLE_RATE
            env = math.sin(min(1.0, p * 5.0) * math.pi * 0.5) * (1.0 - max(0.0, (p - 0.88) / 0.12))
            tone = math.sin(phase) * 0.6 + math.sin(phase * 2.0) * 0.3
            add_sample(s0 + i, tone * env * 0.36)

        for pop_offset in (0.90, 1.04, 1.16):
            p0 = s0 + int(pop_offset * SAMPLE_RATE)
            plen = int(0.10 * SAMPLE_RATE)
            for i in range(plen):
                p = i / plen
                env = math.exp(-p * 18.0)
                add_sample(p0 + i, rng.uniform(-1.0, 1.0) * env * 0.72)

    def trigger_slam(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        length = int(0.42 * SAMPLE_RATE)
        phase = 0.0
        for i in range(length):
            p = i / length
            freq = 155.0 * math.exp(-p * 4.2) + 34.0
            phase += 2.0 * math.pi * freq / SAMPLE_RATE
            env = math.exp(-p * 5.2)
            punch = rng.uniform(-1.0, 1.0) * math.exp(-p * 28.0) * 0.5
            add_sample(s0 + i, (math.sin(phase) * 0.85 + punch) * env * 0.78)

    for idx, sc in enumerate(scenes):
        st = float(sc.get("start", 0.0))
        sfx_kind = sc.get("sfx", "whoosh")
        if idx > 0:
            trigger_whoosh(st)
        if sfx_kind == "turbo":
            trigger_turbo(st + 0.06)
        elif sfx_kind == "dyno":
            trigger_dyno(st + 0.05)
        elif sfx_kind == "slam":
            trigger_slam(st + 0.04)

    with wave.open(sfx_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(buf.tobytes())


def get_active_scene(t: float, scenes: list) -> dict:
    for sc in scenes:
        if sc["start"] <= t <= sc["end"]:
            return sc
    return scenes[-1] if scenes else {"type": "chase", "start": 0.0, "end": 99.0}


def draw_anime_speed_lines(ov_draw: ImageDraw.ImageDraw, t: float, intensity: float = 1.0, tint: tuple = (210, 240, 255)):
    bands = [(230, 325), (1690, 1890)]
    streak_idx = 0
    for y_min, y_max in bands:
        span = y_max - y_min
        for _ in range(7):
            streak_idx += 1
            speed = 2350.0 + (streak_idx % 4) * 480.0
            cycle_w = W + 640.0
            x_head = W + 250.0 - ((t * speed + streak_idx * 317.0) % cycle_w)
            length = 210.0 + (streak_idx % 5) * 75.0
            y_pos = y_min + ((streak_idx * 73) % max(1, span))
            alpha = int(min(185, (68 + (streak_idx % 4) * 28) * intensity))
            thick = 2 + (streak_idx % 3)
            ov_draw.line(
                [(x_head, y_pos), (x_head + length, y_pos - 6)],
                fill=(tint[0], tint[1], tint[2], alpha),
                width=thick
            )


def draw_dyno_gauge(ov_draw: ImageDraw.ImageDraw, t: float, elapsed: float, scene: dict):
    gx, gy, r = 840, 760, 118
    gauge_max = int(scene.get("gauge_max", 9000))
    gauge_unit = str(scene.get("gauge_unit", "RPM")).upper()
    gauge_min = int(gauge_max * 0.35)

    prog = min(1.0, elapsed / 1.25)
    jitter = math.sin(t * 45.0) * (gauge_max * 0.016)
    cur_val = int(gauge_min + (gauge_max - gauge_min) * (prog ** 0.72) + jitter)

    ov_draw.ellipse([gx - r - 10, gy - r - 10, gx + r + 10, gy + r + 10], fill=(244, 63, 94, 55))
    ov_draw.ellipse([gx - r, gy - r, gx + r, gy + r], fill=(10, 16, 30, 232), outline=(244, 63, 94, 255), width=6)

    for tick in range(11):
        ang = math.radians(140.0 + tick * 26.0)
        x1 = gx + math.cos(ang) * (r - 22)
        y1 = gy + math.sin(ang) * (r - 22)
        x2 = gx + math.cos(ang) * (r - 8)
        y2 = gy + math.sin(ang) * (r - 8)
        t_col = (244, 63, 94, 255) if tick >= 8 else (225, 235, 250, 230)
        ov_draw.line([(x1, y1), (x2, y2)], fill=t_col, width=4)

    needle_deg = 140.0 + 260.0 * prog + math.sin(t * 50.0) * 4.5
    rad = math.radians(needle_deg)
    nx = gx + math.cos(rad) * (r - 24)
    ny = gy + math.sin(rad) * (r - 24)
    ov_draw.line([(gx, gy), (nx, ny)], fill=(255, 255, 255, 250), width=6)
    ov_draw.ellipse([gx - 12, gy - 12, gx + 12, gy + 12], fill=(244, 63, 94, 255), outline=(255, 255, 255, 255), width=3)

    val_text = f"{cur_val} {gauge_unit}"
    bbox = ov_draw.textbbox((0, 0), val_text, font=FONT_RPM)
    tw = bbox[2] - bbox[0]
    ov_draw.text((gx - tw // 2, gy + 44), val_text, font=FONT_RPM, fill=(255, 230, 120, 255))


def draw_hud_card(ov_draw: ImageDraw.ImageDraw, t: float, scene: dict):
    title = scene.get("title", "")
    if not title:
        return
    elapsed = t - scene["start"]
    remaining = scene["end"] - t
    ease = max(0.0, min(1.0, elapsed / 0.18, remaining / 0.14))
    if ease <= 0.02:
        return

    accent = tuple(scene.get("accent", [56, 189, 248]))
    card_w, card_h = 580, 154
    x0 = (W - card_w) // 2
    y0 = 345 + (1.0 - ease) * -30.0
    x1, y1 = x0 + card_w, y0 + card_h

    ab = int(228 * ease)
    af = int(255 * ease)
    ag = int(75 * ease)

    ov_draw.rounded_rectangle([x0 - 6, y0 - 6, x1 + 6, y1 + 6], radius=20, fill=(accent[0], accent[1], accent[2], ag))
    ov_draw.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=(10, 16, 30, ab), outline=(accent[0], accent[1], accent[2], af), width=4)
    ov_draw.rounded_rectangle([x0 + 14, y0 + 18, x0 + 26, y1 - 18], radius=5, fill=(accent[0], accent[1], accent[2], af))

    ov_draw.text((x0 + 42, y0 + 14), scene.get("tag", "SPEC").upper(), font=FONT_TAG, fill=(accent[0], accent[1], accent[2], af))
    ov_draw.text((x0 + 42, y0 + 48), title.upper(), font=FONT_TITLE, fill=(255, 255, 255, af))
    ov_draw.text((x0 + 42, y0 + 102), scene.get("subtitle", ""), font=FONT_SUB, fill=(210, 225, 248, af))


def draw_scene_frame(t: float, scene: dict) -> bytes:
    stype = scene.get("type", "chase")
    elapsed = max(0.0, t - scene["start"])
    bg_img = scene.get("_bg_img")

    base = bg_img.copy() if bg_img is not None else Image.new("RGBA", (W, H), (14, 22, 42, 255))
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)

    for band_y in range(0, 480, 10):
        alpha_g = int(120 * (1.0 - band_y / 480.0))
        ov_draw.rectangle([0, band_y, W, band_y + 10], fill=(6, 10, 20, alpha_g))

    if stype == "chase":
        draw_anime_speed_lines(ov_draw, t, intensity=1.15, tint=(255, 225, 180))
        draw_hud_card(ov_draw, t, scene)

    elif stype == "engine":
        draw_anime_speed_lines(ov_draw, t, intensity=1.20, tint=(56, 189, 248))
        draw_hud_card(ov_draw, t, scene)

    elif stype == "dyno":
        draw_dyno_gauge(ov_draw, t, elapsed, scene)
        draw_hud_card(ov_draw, t, scene)

    elif stype == "impact":
        stamp_text = scene.get("stamp", "LEGEND!")
        if stamp_text:
            sx0, sy0, sx1, sy1 = 290, 680, 790, 815
            ov_draw.rounded_rectangle([sx0, sy0, sx1, sy1], radius=18, fill=(225, 29, 72, 238), outline=(255, 255, 255, 255), width=7)
            bbox = ov_draw.textbbox((0, 0), stamp_text.upper(), font=FONT_STAMP)
            tw = bbox[2] - bbox[0]
            ov_draw.text(((W - tw) // 2, sy0 + 26), stamp_text.upper(), font=FONT_STAMP, fill=(255, 255, 255, 255))
        draw_hud_card(ov_draw, t, scene)

    if elapsed < 0.12:
        flash_alpha = int((1.0 - elapsed / 0.12) * 90)
        ov_draw.rectangle([0, 0, W, H], fill=(255, 255, 255, flash_alpha))

    final_img = Image.alpha_composite(base, overlay).convert("RGB")

    zoom = 1.02 + min(0.09, elapsed * 0.024)
    inv_z = 1.0 / zoom
    px, py = W * 0.50, H * 0.64

    road_vib_x = math.sin(t * 28.0) * (3.5 if stype in ("chase", "engine", "dyno") else 1.0)
    road_vib_y = math.cos(t * 36.0) * (3.0 if stype in ("chase", "engine", "dyno") else 1.0)

    shake_dur = 0.30 if scene.get("shake") else 0.15
    sx, sy = road_vib_x, road_vib_y
    if elapsed < shake_dur:
        amp = (16.0 if scene.get("shake") else 7.0) * (1.0 - elapsed / shake_dur)
        sx += math.sin(t * 78.0) * amp
        sy += math.cos(t * 64.0) * amp

    cx_off = px - (px + sx) * inv_z
    cy_off = py - (py + sy) * inv_z
    final_img = final_img.transform(
        (W, H), Image.AFFINE, (inv_z, 0.0, cx_off, 0.0, inv_z, cy_off), fillcolor=(11, 16, 30)
    )

    return final_img.tobytes()


def render_animated_video(audio_path: str, sfx_path: str, ass_path: str, total_duration: float, scenes: list):
    final_dur = total_duration + 0.12
    total_frames = int(final_dur * FPS)
    ass_escaped = ass_path.replace("\\", "/").replace(":", "\\:")

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}",
        "-r", str(FPS),
        "-i", "-",
        "-i", audio_path,
        "-i", sfx_path,
        "-filter_complex",
        f"[0:v]ass='{ass_escaped}'[vout];[1:a]volume=1.0[va];[2:a]volume=0.45[sa];[va][sa]amix=inputs=2:duration=first:dropout_transition=0[aout]",
        "-map", "[vout]",
        "-map", "[aout]",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        OUTPUT_FILE
    ]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    for frame_idx in range(total_frames):
        t = frame_idx / FPS
        active_scene = get_active_scene(t, scenes)
        frame_bytes = draw_scene_frame(t, active_scene)
        proc.stdin.write(frame_bytes)

    proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError("FFmpeg render sırasında hata oluştu.")


async def main():
    temp_dir = "temp_build"
    os.makedirs(temp_dir, exist_ok=True)

    car_name = os.environ.get("CAR_NAME", "").strip()
    rival_car = os.environ.get("RIVAL_CAR", "Toyota Supra MK4").strip() or "Toyota Supra MK4"
    custom_narration = os.environ.get("CUSTOM_NARRATION", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if car_name:
        data = generate_auto_script(car_name, rival_car, custom_narration, gemini_key)
    else:
        with open("script_data.json", "r", encoding="utf-8") as f:
            data = json.load(f)

    audio_path = os.path.join(temp_dir, "voice.mp3")
    sfx_path = os.path.join(temp_dir, "sfx.wav")
    ass_path = os.path.join(temp_dir, "subtitles.ass")

    print("1/3 Seslendirme ve sarı vurgulu tek-satır altyazı üretiliyor...")
    word_events = await generate_tts_and_ass(
        data["narration"],
        data.get("voice", "en-US-ChristopherNeural"),
        data.get("rate", "+12%"),
        audio_path,
        ass_path
    )

    duration = get_audio_duration(audio_path)
    scenes = resolve_scene_timings(data.get("scenes", []), word_events, duration)
    prepare_scene_images(scenes, temp_dir)

    print("2/3 Dyno, turbo ve darbe ses efektleri sentezleniyor...")
    generate_sfx_track(sfx_path, duration + 0.20, scenes)

    print(f"3/3 Gearhead Snapshots render alınıyor ({duration:.2f} sn)...")
    render_animated_video(audio_path, sfx_path, ass_path, duration, scenes)
    print(f"Tamamlandı! Çıktı dosyası: {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
