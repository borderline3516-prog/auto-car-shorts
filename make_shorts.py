import array
import asyncio
import inspect
import json
import math
import os
import random
import re
import subprocess
import wave
import edge_tts
from PIL import Image, ImageDraw, ImageFont

OUTPUT_FILE = "final_shorts.mp4"
W, H = 1080, 1920
FPS = 24
SAMPLE_RATE = 44100
RESAMPLE_LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)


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


FONT_STAMP = load_font(76)
FONT_TITLE = load_font(44)
FONT_SUB = load_font(29)
FONT_TAG = load_font(24)
FONT_GAUGE = load_font(36)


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


def load_and_fit_image(path: str) -> Image.Image:
    img = Image.open(path).convert("RGBA")
    src_w, src_h = img.size
    scale = max(W / src_w, H / src_h)
    new_w, new_h = int(round(src_w * scale)), int(round(src_h * scale))
    img = img.resize((new_w, new_h), RESAMPLE_LANCZOS)
    left = (new_w - W) // 2
    top = (new_h - H) // 2
    return img.crop((left, top, left + W, top + H))


def score_image_for_scene(img: Image.Image) -> dict:
    """Görselin renk imzasına bakarak hangi sahneye ait olduğunu puanlar."""
    small = img.convert("RGB").resize((108, 192))
    px = small.load()

    sunset_diff = 0.0
    cnt_sky = 0
    for y in range(60, 105):
        for x in range(10, 98):
            r, g, b = px[x, y]
            sunset_diff += (r - b)
            cnt_sky += 1
    sunset_score = sunset_diff / max(1, cnt_sky)

    cyan_hood = 0
    for y in range(115, 148):
        for x in range(15, 68):
            r, g, b = px[x, y]
            if b - r > 35 and b > 115:
                cyan_hood += 1
    xray_score = float(cyan_hood)

    top_luma = 0.0
    cnt_top = 0
    for y in range(10, 65):
        for x in range(10, 98):
            r, g, b = px[x, y]
            top_luma += (r + g + b) / 3.0
            cnt_top += 1
    avg_top_luma = top_luma / max(1, cnt_top)

    right_cyan = 0
    for y in range(118, 148):
        for x in range(68, 102):
            r, g, b = px[x, y]
            if b - r > 45 and b > 120:
                right_cyan += 1

    dyno_score = avg_top_luma - (right_cyan * 0.4)
    impact_score = right_cyan * 1.5 - avg_top_luma

    return {
        "chase": sunset_score,
        "engine": xray_score,
        "dyno": dyno_score,
        "impact": impact_score,
    }


def discover_all_scene_images(scenes: list):
    """Klasördeki görselleri bulur ve içeriklerine göre doğru sahnelere otomatik eşleştirir."""
    valid_exts = (".jpg", ".jpeg", ".png", ".webp")
    pool = []
    for folder in ("assets", "."):
        if os.path.isdir(folder):
            for fname in sorted(os.listdir(folder)):
                if fname.lower().endswith(valid_exts) and not fname.startswith("final_"):
                    full_p = os.path.join(folder, fname)
                    img = load_and_fit_image(full_p)
                    scores = score_image_for_scene(img)
                    pool.append({"path": full_p, "img": img, "scores": scores, "used": False})

    print(f"Depoda {len(pool)} adet sahne görseli bulundu.")
    if not pool:
        for sc in scenes:
            sc["_bg_img"] = None
        return

    priority_types = ["chase", "engine", "impact", "dyno"]
    assigned = {}

    for stype in priority_types:
        best_item = None
        best_val = -1e9
        for item in pool:
            if item["used"]:
                continue
            val = item["scores"].get(stype, 0.0)
            if val > best_val:
                best_val = val
                best_item = item
        if best_item is not None:
            best_item["used"] = True
            assigned[stype] = best_item

    for idx, sc in enumerate(scenes):
        stype = sc.get("type", "chase")
        chosen = assigned.get(stype)
        if chosen is None:
            for item in pool:
                if not item["used"]:
                    item["used"] = True
                    chosen = item
                    break
        if chosen is not None:
            print(f"Sahne {idx + 1} ({stype}) eşleşti -> {chosen['path']}")
            sc["_bg_img"] = chosen["img"]
        else:
            sc["_bg_img"] = None


def build_clean_subtitle_groups(word_events: list, max_chars: int = 20) -> list:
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

            if len(candidate_text) > max_chars or len(current) >= 3 or prev_has_punct or pause_gap >= 0.16:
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

    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Liberation Sans,64,&H00FFFFFF,&H0000D7FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,5,2,8,50,50,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    groups = build_clean_subtitle_groups(word_events, max_chars=20)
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
        return [{"type": "chase", "start": 0.0, "end": total_duration + 0.5}]

    resolved = [dict(sc) for sc in scenes]
    resolved[0]["start"] = float(resolved[0].get("start", 0.0))

    for i in range(1, len(resolved)):
        sc = resolved[i]
        trig = sc.get("trigger_word", "").strip().lower()
        min_start = resolved[i - 1]["start"] + 1.4
        matched_time = None

        if trig and word_events:
            for ev in word_events:
                if ev["start"] < min_start:
                    continue
                clean_w = re.sub(r"[^a-z0-9\-]", "", ev["word"].lower())
                if trig in clean_w or clean_w == trig:
                    matched_time = max(min_start, ev["start"] - 0.14)
                    break

        if matched_time is not None:
            sc["start"] = matched_time
        else:
            sc["start"] = max(min_start, float(sc.get("start", min_start)))

    for i in range(len(resolved) - 1):
        resolved[i]["end"] = resolved[i + 1]["start"]
    resolved[-1]["end"] = total_duration + 0.5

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
        env_all = min(1.0, t_sec / 0.3) * min(1.0, max(0.0, (total_duration - t_sec) / 0.3))
        buf[i] = int(hum * env_all * 0.075 * 32767)

    def add_sample(idx: int, val: float):
        if 0 <= idx < num_samples:
            mixed = buf[idx] + int(val * 32767)
            buf[idx] = max(-32767, min(32767, mixed))

    def trigger_whoosh(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        length = int(0.32 * SAMPLE_RATE)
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
        spool_len = int(0.50 * SAMPLE_RATE)
        phase = 0.0
        for i in range(spool_len):
            p = i / spool_len
            freq = 1150.0 + 2850.0 * (p ** 1.3)
            phase += 2.0 * math.pi * freq / SAMPLE_RATE
            env = (p ** 0.8) * (1.0 - max(0.0, (p - 0.85) / 0.15))
            add_sample(s0 + i, math.sin(phase) * env * 0.22)

        bov_start = s0 + spool_len - int(0.04 * SAMPLE_RATE)
        bov_len = int(0.30 * SAMPLE_RATE)
        for i in range(bov_len):
            p = i / bov_len
            env = math.exp(-p * 6.5) * math.sin(min(1.0, p * 12.0) * math.pi * 0.5)
            flutter = 0.65 + 0.35 * math.sin(2.0 * math.pi * 38.0 * (i / SAMPLE_RATE))
            noise = rng.uniform(-1.0, 1.0)
            add_sample(bov_start + i, noise * env * flutter * 0.52)

    def trigger_dyno(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        rev_len = int(0.95 * SAMPLE_RATE)
        phase = 0.0
        for i in range(rev_len):
            p = i / rev_len
            freq = 95.0 + 240.0 * (p ** 1.15)
            phase += 2.0 * math.pi * freq / SAMPLE_RATE
            env = math.sin(min(1.0, p * 5.0) * math.pi * 0.5) * (1.0 - max(0.0, (p - 0.88) / 0.12))
            tone = math.sin(phase) * 0.6 + math.sin(phase * 2.0) * 0.3
            add_sample(s0 + i, tone * env * 0.35)

        for pop_offset in (0.92, 1.06):
            p0 = s0 + int(pop_offset * SAMPLE_RATE)
            plen = int(0.11 * SAMPLE_RATE)
            for i in range(plen):
                p = i / plen
                env = math.exp(-p * 18.0)
                add_sample(p0 + i, rng.uniform(-1.0, 1.0) * env * 0.72)

    def trigger_slam(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        length = int(0.45 * SAMPLE_RATE)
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
            trigger_turbo(st + 0.08)
        elif sfx_kind == "dyno":
            trigger_dyno(st + 0.06)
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
        (240, 410),
        (650, 1080),
        (1650, 1880),
    ]
    streak_idx = 0
    for y_min, y_max in bands:
        span = y_max - y_min
        for k in range(6):
            streak_idx += 1
            speed = 2150.0 + (streak_idx % 4) * 450.0
            cycle_w = W + 640.0
            x_head = W + 250.0 - ((t * speed + streak_idx * 317.0) % cycle_w)
            length = 190.0 + (streak_idx % 5) * 70.0
            y_pos = y_min + ((streak_idx * 73) % max(1, span))
            alpha = int(min(175, (62 + (streak_idx % 4) * 28) * intensity))
            thick = 2 + (streak_idx % 3)
            ov_draw.line(
                [(x_head, y_pos), (x_head + length, y_pos - 4)],
                fill=(tint[0], tint[1], tint[2], alpha),
                width=thick
            )


def draw_mascot_character(
    ov_draw: ImageDraw.ImageDraw,
    t: float,
    is_speaking: bool,
    hip_x: float,
    roof_y: float,
    scale: float,
    pose: str,
    facing: int = 1
):
    """Kanal maskotu kırmızı atkılı karakterin el hareketleri ve konuşma animasyonu."""
    step_bounce = abs(math.sin(t * 7.5)) * 7.0 * scale if pose == "point_forward" else math.sin(t * 10.0) * 4.5 * scale
    hy = roof_y - 96.0 * scale - step_bounce

    lean = 14.0 * scale * facing if pose in ("point_engine_left", "point_forward", "point_gauge") else 0.0
    sx = hip_x + lean
    sy = hy - 84.0 * scale
    head_x = sx + 5.0 * scale * facing
    head_y = sy - 48.0 * scale

    # Rüzgârda dalgalanan ikonik kırmızı atkı (bakış yönünün tersine uçar)
    wind_dir = -facing
    w1 = math.sin(t * 19.0) * 14.0 * scale
    w2 = math.cos(t * 16.0) * 19.0 * scale
    scarf = [
        (sx - 6.0 * scale * wind_dir, sy - 6.0 * scale),
        (sx + 74.0 * scale * wind_dir, sy - 18.0 * scale + w1),
        (sx + 142.0 * scale * wind_dir, sy - 6.0 * scale + w2),
        (sx + 132.0 * scale * wind_dir, sy + 14.0 * scale + w2),
        (sx + 68.0 * scale * wind_dir, sy + 6.0 * scale + w1),
        (sx - 2.0 * scale * wind_dir, sy + 8.0 * scale),
    ]
    ov_draw.polygon(scarf, fill=(235, 42, 48, 255), outline=(12, 15, 22, 255), width=max(2, int(4 * scale)))

    # Bacaklar ve kırmızı ayakkabılar (tavana sağlam basar)
    w_leg_out = max(4, int(15 * scale))
    w_leg_in = max(2, int(8 * scale))
    for spread in (-22.0 * scale, 24.0 * scale):
        fx = hip_x + spread
        fy = roof_y
        kx = hip_x + spread * 0.6 + 6.0 * scale * facing
        ky = (hy + fy) * 0.5
        ov_draw.line([(hip_x, hy), (kx, ky), (fx, fy)], fill=(12, 15, 22, 255), width=w_leg_out)
        ov_draw.line([(hip_x, hy), (kx, ky), (fx, fy)], fill=(248, 250, 255, 255), width=w_leg_in)
        ov_draw.line(
            [(fx - 6.0 * scale, fy), (fx + 16.0 * scale * facing, fy)],
            fill=(235, 42, 48, 255), width=max(3, int(9 * scale))
        )

    # Gövde
    ov_draw.line([(hip_x, hy), (sx, sy)], fill=(12, 15, 22, 255), width=max(5, int(17 * scale)))
    ov_draw.line([(hip_x, hy), (sx, sy)], fill=(248, 250, 255, 255), width=max(3, int(10 * scale)))

    # Sahneye özel el hareketleri (jestler)
    gw = math.sin(t * 12.0) * 14.0 * scale
    if pose == "point_engine_left":
        # Sol-aşağı kaputtaki 2JZ turboları gösterir
        lead_elb = (sx - 56.0 * scale, sy + 34.0 * scale)
        lead_hnd = (sx - 122.0 * scale, sy + 88.0 * scale + gw * 0.45)
        back_elb = (sx + 38.0 * scale, sy - 22.0 * scale)
        back_hnd = (sx + 54.0 * scale, sy - 66.0 * scale + gw)
    elif pose == "point_gauge":
        # Sağ-yukarı canlı WHP DYNO ibresini işaret eder, diğer eliyle egzoz alevlerini gösterir
        lead_elb = (sx + 62.0 * scale, sy - 38.0 * scale)
        lead_hnd = (sx + 132.0 * scale, sy - 86.0 * scale + gw * 0.5)
        back_elb = (sx - 52.0 * scale, sy + 24.0 * scale)
        back_hnd = (sx - 106.0 * scale, sy + 64.0 * scale - gw * 0.4)
    elif pose == "celebrate":
        # Finalde iki el havada zafer hareketi
        lead_elb = (sx + 44.0 * scale, sy - 38.0 * scale)
        lead_hnd = (sx + 68.0 * scale, sy - 94.0 * scale + gw)
        back_elb = (sx - 44.0 * scale, sy - 38.0 * scale)
        back_hnd = (sx - 68.0 * scale, sy - 94.0 * scale - gw)
    else:
        # Otoyolda ileri doğru yol gösterip heyecanla el sallar
        lead_elb = (sx + 52.0 * scale * facing, sy - 10.0 * scale)
        lead_hnd = (sx + 108.0 * scale * facing, sy - 32.0 * scale + gw)
        back_elb = (sx - 34.0 * scale * facing, sy + 26.0 * scale)
        back_hnd = (hip_x - 10.0 * scale * facing, hy - 8.0 * scale)

    w_arm_out = max(4, int(14 * scale))
    w_arm_in = max(2, int(7 * scale))
    for elb, hnd in ((back_elb, back_hnd), (lead_elb, lead_hnd)):
        ov_draw.line([(sx, sy), elb, hnd], fill=(12, 15, 22, 255), width=w_arm_out)
        ov_draw.line([(sx, sy), elb, hnd], fill=(248, 250, 255, 255), width=w_arm_in)
        hr = 7.5 * scale
        ov_draw.ellipse(
            [hnd[0] - hr, hnd[1] - hr, hnd[0] + hr, hnd[1] + hr],
            fill=(248, 250, 255, 255), outline=(12, 15, 22, 255), width=max(2, int(3 * scale))
        )

    # İşaret parmağı uzantısı (gösterme sahnelerinde net vurgulu el hareketi)
    if pose in ("point_engine_left", "point_gauge", "point_forward"):
        dir_x = -1.0 if pose == "point_engine_left" else (1.0 if pose == "point_gauge" else float(facing))
        dir_y = 0.75 if pose == "point_engine_left" else (-0.65 if pose == "point_gauge" else -0.25)
        tip = (lead_hnd[0] + dir_x * 20.0 * scale, lead_hnd[1] + dir_y * 20.0 * scale)
        ov_draw.line([lead_hnd, tip], fill=(12, 15, 22, 255), width=max(3, int(9 * scale)))
        ov_draw.line([lead_hnd, tip], fill=(248, 250, 255, 255), width=max(2, int(5 * scale)))

    # Kafa, gözler ve konuşmaya duyarlı ağız
    hr = 36.0 * scale
    ov_draw.ellipse(
        [head_x - hr, head_y - hr, head_x + hr, head_y + hr],
        fill=(250, 252, 255, 255), outline=(12, 15, 22, 255), width=max(3, int(5 * scale))
    )
    er = 4.5 * scale
    eye1_x = head_x + 6.0 * scale * facing
    eye2_x = head_x + 20.0 * scale * facing
    ov_draw.ellipse([eye1_x - er, head_y - 10.0 * scale - er, eye1_x + er, head_y - 10.0 * scale + er], fill=(12, 15, 22, 255))
    ov_draw.ellipse([eye2_x - er, head_y - 10.0 * scale - er, eye2_x + er, head_y - 10.0 * scale + er], fill=(12, 15, 22, 255))

    m_x0 = min(eye1_x, eye2_x)
    m_x1 = max(eye1_x, eye2_x) + 4.0 * scale
    if is_speaking:
        mo = (5.0 + abs(math.sin(t * 28.0)) * 10.0) * scale
        ov_draw.ellipse(
            [m_x0, head_y + 5.0 * scale, m_x1, head_y + 5.0 * scale + mo],
            fill=(215, 45, 55, 255), outline=(12, 15, 22, 255), width=max(2, int(3 * scale))
        )
    else:
        ov_draw.arc([m_x0, head_y + 3.0 * scale, m_x1, head_y + 15.0 * scale], start=10, end=170, fill=(12, 15, 22, 255), width=max(2, int(3 * scale)))


def draw_hud_card(ov_draw: ImageDraw.ImageDraw, t: float, scene: dict):
    """Mekanik çizgisiz temiz üst teknik bilgi kartı (hedefi artık karakter eliyle gösterir)."""
    title = scene.get("title", "")
    if not title:
        return
    elapsed = t - scene["start"]
    remaining = scene["end"] - t
    ease = max(0.0, min(1.0, elapsed / 0.20, remaining / 0.16))
    if ease <= 0.02:
        return

    accent = tuple(scene.get("accent", [56, 189, 248]))
    card_w, card_h = 560, 162
    x0 = 260
    y0 = 425 + (1.0 - ease) * -35.0
    x1, y1 = x0 + card_w, y0 + card_h

    ab = int(225 * ease)
    af = int(255 * ease)
    ag = int(80 * ease)

    ov_draw.rounded_rectangle([x0 - 6, y0 - 6, x1 + 6, y1 + 6], radius=20, fill=(accent[0], accent[1], accent[2], ag))
    ov_draw.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=(10, 16, 30, ab), outline=(accent[0], accent[1], accent[2], af), width=4)
    ov_draw.rounded_rectangle([x0 + 14, y0 + 18, x0 + 26, y1 - 18], radius=5, fill=(accent[0], accent[1], accent[2], af))

    ov_draw.text((x0 + 42, y0 + 15), scene.get("tag", "SPEC").upper(), font=FONT_TAG, fill=(accent[0], accent[1], accent[2], af))
    ov_draw.text((x0 + 42, y0 + 50), title.upper(), font=FONT_TITLE, fill=(255, 255, 255, af))
    ov_draw.text((x0 + 42, y0 + 106), scene.get("subtitle", ""), font=FONT_SUB, fill=(205, 220, 245, af))


def draw_scene_frame(t: float, is_speaking: bool, scene: dict) -> bytes:
    stype = scene.get("type", "chase")
    elapsed = max(0.0, t - scene["start"])
    bg_img = scene.get("_bg_img")

    if bg_img is not None:
        base = bg_img.copy()
    else:
        base = Image.new("RGBA", (W, H), (14, 22, 42, 255))

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)

    for band_y in range(0, 560, 10):
        alpha_g = int(125 * (1.0 - band_y / 560.0))
        ov_draw.rectangle([0, band_y, W, band_y + 10], fill=(6, 10, 20, alpha_g))

    if stype == "chase":
        draw_anime_speed_lines(ov_draw, t, intensity=1.0, tint=(255, 220, 175))
        draw_hud_card(ov_draw, t, scene)
        draw_mascot_character(ov_draw, t, is_speaking, hip_x=575, roof_y=1235, scale=0.88, pose="point_forward", facing=-1)

    elif stype == "engine":
        pulse_a = int(32 + 24 * math.sin(t * 18.0))
        ov_draw.ellipse([180, 1020, 880, 1520], fill=(56, 189, 248, pulse_a))
        draw_anime_speed_lines(ov_draw, t, intensity=1.2, tint=(56, 189, 248))
        draw_hud_card(ov_draw, t, scene)
        draw_mascot_character(ov_draw, t, is_speaking, hip_x=645, roof_y=948, scale=0.92, pose="point_engine_left", facing=-1)

    elif stype == "dyno":
        prog = min(1.0, elapsed / 1.4)
        hp_val = int(276 + (1040 - 276) * (prog ** 0.75) + math.sin(t * 35.0) * 14)
        gx, gy = 845, 855
        ov_draw.ellipse([gx - 128, gy - 128, gx + 128, gy + 128], fill=(10, 16, 30, 235), outline=(52, 211, 153, 255), width=6)
        ov_draw.arc([gx - 104, gy - 104, gx + 104, gy + 104], start=140, end=40, fill=(38, 52, 75, 255), width=14)
        sweep_end = 140 + int(260 * prog)
        ov_draw.arc([gx - 104, gy - 104, gx + 104, gy + 104], start=140, end=sweep_end, fill=(244, 63, 94, 255), width=14)
        ov_draw.text((gx - 68, gy - 26), f"{hp_val}", font=FONT_GAUGE, fill=(255, 255, 255, 255))
        ov_draw.text((gx - 52, gy + 24), "WHP DYNO", font=FONT_TAG, fill=(52, 211, 153, 255))

        flame_a = int(45 + 35 * math.sin(t * 42.0))
        ov_draw.ellipse([20, 1340, 290, 1540], fill=(251, 146, 60, flame_a))
        draw_hud_card(ov_draw, t, scene)
        draw_mascot_character(ov_draw, t, is_speaking, hip_x=515, roof_y=1125, scale=0.90, pose="point_gauge", facing=1)

    elif stype == "impact":
        stamp_text = scene.get("stamp", "LEGEND!")
        if stamp_text:
            sx0, sy0, sx1, sy1 = 230, 725, 850, 865
            ov_draw.rounded_rectangle([sx0, sy0, sx1, sy1], radius=18, fill=(225, 29, 72, 235), outline=(255, 255, 255, 255), width=7)
            bbox = ov_draw.textbbox((0, 0), stamp_text.upper(), font=FONT_STAMP)
            tw = bbox[2] - bbox[0]
            ov_draw.text(((W - tw) // 2, 752), stamp_text.upper(), font=FONT_STAMP, fill=(255, 255, 255, 255))
        draw_hud_card(ov_draw, t, scene)
        draw_mascot_character(ov_draw, t, is_speaking, hip_x=445, roof_y=1175, scale=0.92, pose="celebrate", facing=1)

    if elapsed < 0.14:
        flash_alpha = int((1.0 - elapsed / 0.14) * 95)
        ov_draw.rectangle([0, 0, W, H], fill=(255, 255, 255, flash_alpha))

    final_img = Image.alpha_composite(base, overlay).convert("RGB")

    zoom = 1.02 + min(0.085, elapsed * 0.022)
    inv_z = 1.0 / zoom
    px, py = W * 0.5, H * 0.66

    road_vib_x = math.sin(t * 26.0) * (3.5 if stype in ("chase", "engine", "dyno") else 1.0)
    road_vib_y = math.cos(t * 34.0) * (3.0 if stype in ("chase", "engine", "dyno") else 1.0)

    shake_dur = 0.35 if scene.get("shake") else 0.18
    sx, sy = road_vib_x, road_vib_y
    if elapsed < shake_dur:
        amp = (18.0 if scene.get("shake") else 8.0) * (1.0 - elapsed / shake_dur)
        sx += math.sin(t * 75.0) * amp
        sy += math.cos(t * 62.0) * amp

    cx_off = px - (px + sx) * inv_z
    cy_off = py - (py + sy) * inv_z
    final_img = final_img.transform(
        (W, H), Image.AFFINE, (inv_z, 0.0, cx_off, 0.0, inv_z, cy_off), fillcolor=(11, 16, 30)
    )

    return final_img.tobytes()


def render_animated_video(audio_path: str, sfx_path: str, ass_path: str, word_events: list, total_duration: float, scenes: list):
    final_dur = total_duration + 0.15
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
    ev_idx = 0
    num_ev = len(word_events)

    for frame_idx in range(total_frames):
        t = frame_idx / FPS
        while ev_idx < num_ev and word_events[ev_idx]["end"] < t:
            ev_idx += 1
        is_speaking = ev_idx < num_ev and (word_events[ev_idx]["start"] - 0.04 <= t <= word_events[ev_idx]["end"] + 0.04)
        active_scene = get_active_scene(t, scenes)
        frame_bytes = draw_scene_frame(t, is_speaking, active_scene)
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
        data.get("rate", "+10%"),
        audio_path,
        ass_path
    )

    duration = get_audio_duration(audio_path)
    scenes = resolve_scene_timings(data.get("scenes", []), word_events, duration)
    discover_all_scene_images(scenes)

    print("2/3 Dyno, turbo ve darbe ses efektleri sentezleniyor...")
    generate_sfx_track(sfx_path, duration + 0.25, scenes)

    print(f"3/3 2.5D Anime + Karakterli Toyota Supra MK4 render alınıyor ({duration:.2f} sn)...")
    render_animated_video(audio_path, sfx_path, ass_path, word_events, duration, scenes)
    print(f"Tamamlandı! Çıktı dosyası: {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
