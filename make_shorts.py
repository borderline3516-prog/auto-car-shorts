import array
import asyncio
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


def try_huggingface_image(prompt: str, hf_token: str) -> Image.Image | None:
    if not hf_token:
        return None
    InferenceClient = ensure_hf_client()
    attempts = [
        ("hf-inference", "black-forest-labs/FLUX.1-schnell"),
        ("hf-inference", "stabilityai/stable-diffusion-xl-base-1.0"),
        (None, "black-forest-labs/FLUX.1-schnell"),
    ]
    for provider, model_id in attempts:
        try:
            client = InferenceClient(provider=provider, token=hf_token) if provider else InferenceClient(token=hf_token)
            try:
                raw_img = client.text_to_image(prompt, model=model_id, width=768, height=1344)
            except TypeError:
                raw_img = client.text_to_image(prompt, model=model_id)
            if raw_img and raw_img.size[0] >= 256:
                print(f"Hugging Face ({model_id}) başarılı.")
                return raw_img
        except Exception as exc:
            print(f"HF denemesi ({provider}/{model_id}) atlandı: {exc}")
    return None


def try_pollinations_image(prompt: str, scene_idx: int) -> Image.Image | None:
    encoded = urllib.parse.quote(prompt, safe="")
    seed = 100 + scene_idx * 37
    urls = [
        f"https://image.pollinations.ai/prompt/{encoded}?width=768&height=1344&model=flux&seed={seed}&nologo=true",
        f"https://image.pollinations.ai/prompt/{encoded}?width=768&height=1344&seed={seed}&nologo=true",
    ]
    for attempt in range(2):
        for url in urls:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=75) as resp:
                    data = resp.read()
                img = Image.open(io.BytesIO(data))
                img.load()
                if img.size[0] >= 256 and img.size[1] >= 256:
                    print(f"Yedek FLUX motoru (Pollinations) Sahne {scene_idx + 1} için başarılı.")
                    return img
            except Exception as exc:
                print(f"Yedek motor deneme {attempt + 1} uyarısı: {exc}")
                time.sleep(2)
    return None


def generate_ai_scene_image(prompt: str, scene_idx: int, temp_dir: str) -> Image.Image:
    if not prompt:
        raise RuntimeError(f"Sahne {scene_idx + 1} için script_data.json içinde 'prompt' alanı eksik!")

    hf_token = os.environ.get("HF_TOKEN", "").strip()
    print(f"Sahne {scene_idx + 1} AI ile çiziliyor (HF_TOKEN aktif: {bool(hf_token)})...")

    raw_img = try_huggingface_image(prompt, hf_token)
    if raw_img is None:
        raw_img = try_pollinations_image(prompt, scene_idx)

    if raw_img is None:
        raise RuntimeError(f"Sahne {scene_idx + 1} hiçbir AI görsel servisinden indirilemedi.")

    save_path = os.path.join(temp_dir, f"ai_scene_{scene_idx + 1}.png")
    raw_img.save(save_path)
    return fit_pil_image(raw_img)


def prepare_scene_images(scenes: list, temp_dir: str):
    """Önce assets/ içindeki manuel görsellere bakar; yoksa AI ile 4 sahneyi otomatik çizer."""
    valid_exts = (".jpg", ".jpeg", ".png", ".webp")
    search_folders = ["assets"] if os.path.isdir("assets") else ["."]
    all_files = []

    for folder in search_folders:
        for fname in sorted(os.listdir(folder), key=natural_sort_key):
            if fname.lower().endswith(valid_exts) and not fname.startswith("final_"):
                all_files.append(os.path.join(folder, fname))

    used_paths = set()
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
            sc["_bg_img"] = generate_ai_scene_image(sc.get("prompt", ""), idx, temp_dir)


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
            sc["start"] = max(min_start, float(sc.get("start", min_start)))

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
    bands = [
        (230, 325),
        (1690, 1890),
    ]
    streak_idx = 0
    for y_min, y_max in bands:
        span = y_max - y_min
        for k in range(7):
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
