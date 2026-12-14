import array
import asyncio
import inspect
import json
import math
import os
import random
import subprocess
import wave
import edge_tts
from PIL import Image, ImageChops, ImageDraw, ImageFont

OUTPUT_FILE = "final_shorts.mp4"
W, H = 1080, 1920
FPS = 24
SAMPLE_RATE = 44100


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
Style: Default,Liberation Sans,74,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,3,8,60,60,185,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    chunk_size = 3
    for i in range(0, len(word_events), chunk_size):
        group = word_events[i:i + chunk_size]
        start_t = format_ass_time(group[0]["start"])
        end_t = format_ass_time(group[-1]["end"] + 0.10)
        phrase = " ".join(w["word"].upper() for w in group).replace("{", "").replace("}", "").replace("\n", " ")
        lines.append(f"Dialogue: 0,{start_t},{end_t},Default,,0,0,0,,{phrase}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(lines))

    return word_events


def generate_sfx_track(sfx_path: str, total_duration: float, scenes: list):
    num_samples = int(total_duration * SAMPLE_RATE) + SAMPLE_RATE
    buf = array.array("h", [0] * num_samples)
    rng = random.Random(42)

    def add_sample(idx: int, val: float):
        if 0 <= idx < num_samples:
            mixed = buf[idx] + int(val * 32767)
            buf[idx] = max(-32767, min(32767, mixed))

    def trigger_whoosh(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        length = int(0.34 * SAMPLE_RATE)
        lp = 0.0
        for i in range(length):
            p = i / length
            env = math.sin(p * math.pi) ** 1.4
            alpha = 0.04 + 0.28 * math.sin(p * math.pi)
            noise = rng.uniform(-1.0, 1.0)
            lp = lp + alpha * (noise - lp)
            add_sample(s0 + i, lp * env * 0.55)

    def trigger_turbo(t_start: float):
        s0 = int(t_start * SAMPLE_RATE)
        spool_len = int(0.55 * SAMPLE_RATE)
        phase = 0.0
        for i in range(spool_len):
            p = i / spool_len
            freq = 1100.0 + 2900.0 * (p ** 1.3)
            phase += 2.0 * math.pi * freq / SAMPLE_RATE
            env = (p ** 0.8) * (1.0 - max(0.0, (p - 0.85) / 0.15))
            add_sample(s0 + i, math.sin(phase) * env * 0.24)

        bov_start = s0 + spool_len - int(0.04 * SAMPLE_RATE)
        bov_len = int(0.32 * SAMPLE_RATE)
        for i in range(bov_len):
            p = i / bov_len
            env = math.exp(-p * 6.5) * math.sin(min(1.0, p * 12.0) * math.pi * 0.5)
            flutter = 0.65 + 0.35 * math.sin(2.0 * math.pi * 38.0 * (i / SAMPLE_RATE))
            noise = rng.uniform(-1.0, 1.0)
            add_sample(bov_start + i, noise * env * flutter * 0.55)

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

    # Sahne geçişlerine otomatik SFX yerleştir
    for idx, sc in enumerate(scenes):
        st = float(sc.get("start", 0.0))
        sfx_kind = sc.get("sfx", "whoosh")
        if idx > 0:
            trigger_whoosh(st)
        if sfx_kind == "turbo":
            trigger_turbo(st + 0.12)
        elif sfx_kind == "slam":
            trigger_slam(st + 0.05)

    with wave.open(sfx_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(buf.tobytes())


def shift_poly(poly: list, dx: float, dy: float) -> list:
    return [(x + dx, y + dy) for x, y in poly]


def get_active_scene(t: float, scenes: list) -> dict:
    for sc in scenes:
        if sc["start"] <= t <= sc["end"]:
            return sc
    return scenes[-1] if scenes else {"type": "chase", "start": 0.0, "end": 99.0}


def draw_stickman(
    draw: ImageDraw.ImageDraw,
    t: float,
    is_speaking: bool,
    hip_x: float,
    hip_y: float,
    roof_y: float,
    scale: float,
    pose: str
):
    walk_phase = t * 7.0
    step_bounce = abs(math.sin(walk_phase)) * 8.0 * scale if pose == "walk" else math.sin(t * 10.0) * 4.0 * scale
    hy = hip_y - step_bounce

    lean = 16 * scale if pose in ("point_engine", "surf") else (0 if pose == "celebrate" else 6 * scale)
    sx = hip_x + lean
    sy = hy - 86 * scale
    head_x = sx + 6 * scale
    head_y = sy - 50 * scale

    # Rüzgârda dalgalanan kırmızı atkı
    w1 = math.sin(t * 18.0) * 14 * scale
    w2 = math.cos(t * 15.0) * 18 * scale
    scarf = [
        (sx - 8 * scale, sy - 6 * scale),
        (sx - 72 * scale, sy - 18 * scale + w1),
        (sx - 138 * scale, sy - 6 * scale + w2),
        (sx - 128 * scale, sy + 14 * scale + w2),
        (sx - 66 * scale, sy + 6 * scale + w1),
        (sx - 4 * scale, sy + 8 * scale),
    ]
    draw.polygon(scarf, fill=(235, 45, 45, 255), outline=(12, 15, 22, 255), width=max(2, int(4 * scale)))

    # Bacaklar
    w_leg_out = max(4, int(15 * scale))
    w_leg_in = max(2, int(8 * scale))
    if pose == "walk":
        swing = math.sin(walk_phase) * 28 * scale
        for side in (-1, 1):
            fx = hip_x + side * swing
            fy = roof_y - max(0.0, -side * math.cos(walk_phase) * 15 * scale)
            kx = (hip_x + fx) * 0.5 + 12 * scale
            ky = (hy + fy) * 0.5 - 5 * scale
            draw.line([(hip_x, hy), (kx, ky), (fx, fy)], fill=(12, 15, 22, 255), width=w_leg_out)
            draw.line([(hip_x, hy), (kx, ky), (fx, fy)], fill=(245, 248, 255, 255), width=w_leg_in)
            draw.line([(fx - 5 * scale, fy), (fx + 16 * scale, fy)], fill=(235, 45, 45, 255), width=max(3, int(9 * scale)))
    elif pose == "surf":
        # Geniş denge duruşu (drift sırasında)
        for side, spread in ((-1, -34 * scale), (1, 38 * scale)):
            fx = hip_x + spread
            fy = roof_y
            kx = hip_x + spread * 0.65
            ky = (hy + fy) * 0.5 + 6 * scale
            draw.line([(hip_x, hy), (kx, ky), (fx, fy)], fill=(12, 15, 22, 255), width=w_leg_out)
            draw.line([(hip_x, hy), (kx, ky), (fx, fy)], fill=(245, 248, 255, 255), width=w_leg_in)
            draw.line([(fx - 6 * scale, fy), (fx + 16 * scale, fy)], fill=(235, 45, 45, 255), width=max(3, int(9 * scale)))
    else:
        for spread in (-18 * scale, 22 * scale):
            fx = hip_x + spread
            fy = roof_y
            kx = (hip_x + fx) * 0.5 + 8 * scale
            ky = (hy + fy) * 0.5
            draw.line([(hip_x, hy), (kx, ky), (fx, fy)], fill=(12, 15, 22, 255), width=w_leg_out)
            draw.line([(hip_x, hy), (kx, ky), (fx, fy)], fill=(245, 248, 255, 255), width=w_leg_in)
            draw.line([(fx - 5 * scale, fy), (fx + 16 * scale, fy)], fill=(235, 45, 45, 255), width=max(3, int(9 * scale)))

    # Gövde
    draw.line([(hip_x, hy), (sx, sy)], fill=(12, 15, 22, 255), width=max(5, int(17 * scale)))
    draw.line([(hip_x, hy), (sx, sy)], fill=(245, 248, 255, 255), width=max(3, int(10 * scale)))

    # Kollar
    gw = math.sin(t * 11.0) * 12 * scale
    if pose == "point_engine":
        r_elb = (sx + 46 * scale, sy + 28 * scale)
        r_hnd = (sx + 96 * scale, sy + 64 * scale + gw * 0.4)
        l_elb = (sx - 34 * scale, sy - 20 * scale)
        l_hnd = (sx - 48 * scale, sy - 64 * scale + gw)
    elif pose == "surf":
        r_elb = (sx + 48 * scale, sy - 16 * scale + gw * 0.5)
        r_hnd = (sx + 92 * scale, sy - 36 * scale + gw)
        l_elb = (sx - 48 * scale, sy - 12 * scale - gw * 0.5)
        l_hnd = (sx - 92 * scale, sy - 30 * scale - gw)
    elif pose == "celebrate":
        r_elb = (sx + 42 * scale, sy - 34 * scale)
        r_hnd = (sx + 66 * scale, sy - 86 * scale + gw)
        l_elb = (sx - 42 * scale, sy - 34 * scale)
        l_hnd = (sx - 66 * scale, sy - 86 * scale - gw)
    else:
        r_elb = (sx + 44 * scale, sy - 4 * scale)
        r_hnd = (sx + 84 * scale, sy - 22 * scale + gw)
        l_elb = (sx - 32 * scale, sy + 30 * scale)
        l_hnd = (hip_x - 8 * scale, hy - 8 * scale)

    w_arm_out = max(4, int(14 * scale))
    w_arm_in = max(2, int(7 * scale))
    for elb, hnd in ((l_elb, l_hnd), (r_elb, r_hnd)):
        draw.line([(sx, sy), elb, hnd], fill=(12, 15, 22, 255), width=w_arm_out)
        draw.line([(sx, sy), elb, hnd], fill=(245, 248, 255, 255), width=w_arm_in)
        hr = 7 * scale
        draw.ellipse([hnd[0] - hr, hnd[1] - hr, hnd[0] + hr, hnd[1] + hr], fill=(245, 248, 255, 255), outline=(12, 15, 22, 255), width=max(2, int(3 * scale)))

    # Kafa ve Yüz
    hr = 36 * scale
    draw.ellipse([head_x - hr, head_y - hr, head_x + hr, head_y + hr], fill=(248, 250, 255, 255), outline=(12, 15, 22, 255), width=max(3, int(5 * scale)))
    er = 4.5 * scale
    draw.ellipse([head_x + 5 * scale - er, head_y - 10 * scale - er, head_x + 5 * scale + er, head_y - 10 * scale + er], fill=(12, 15, 22, 255))
    draw.ellipse([head_x + 20 * scale - er, head_y - 10 * scale - er, head_x + 20 * scale + er, head_y - 10 * scale + er], fill=(12, 15, 22, 255))

    if is_speaking:
        mo = (5 + abs(math.sin(t * 28.0)) * 10) * scale
        draw.ellipse(
            [head_x + 6 * scale, head_y + 5 * scale, head_x + 24 * scale, head_y + 5 * scale + mo],
            fill=(215, 45, 55, 255), outline=(12, 15, 22, 255), width=max(2, int(3 * scale))
        )
    else:
        draw.arc([head_x + 6 * scale, head_y + 3 * scale, head_x + 24 * scale, head_y + 15 * scale], start=10, end=170, fill=(12, 15, 22, 255), width=max(2, int(3 * scale)))


def draw_hud_card(ov_draw: ImageDraw.ImageDraw, t: float, scene: dict, tx: float, ty: float):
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
    y0 = 435 + (1.0 - ease) * -35.0
    x1, y1 = x0 + card_w, y0 + card_h

    ab = int(220 * ease)
    af = int(255 * ease)
    ag = int(75 * ease)

    ov_draw.rounded_rectangle([x0 - 6, y0 - 6, x1 + 6, y1 + 6], radius=20, fill=(accent[0], accent[1], accent[2], ag))
    ov_draw.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=(11, 17, 32, ab), outline=(accent[0], accent[1], accent[2], af), width=4)
    ov_draw.rounded_rectangle([x0 + 14, y0 + 18, x0 + 26, y1 - 18], radius=5, fill=(accent[0], accent[1], accent[2], af))

    ov_draw.text((x0 + 42, y0 + 15), scene.get("tag", "SPEC").upper(), font=FONT_TAG, fill=(accent[0], accent[1], accent[2], af))
    ov_draw.text((x0 + 42, y0 + 50), title.upper(), font=FONT_TITLE, fill=(255, 255, 255, af))
    ov_draw.text((x0 + 42, y0 + 106), scene.get("subtitle", ""), font=FONT_SUB, fill=(205, 220, 245, af))

    # Kırıklı pointer çizgisi
    sx, sy = x0 + card_w * 0.5, y1
    mx = sx + (tx - sx) * 0.45
    my = sy + 95
    cx = sx + (tx - sx) * ease
    cy = sy + (ty - sy) * ease
    cmx = sx + (mx - sx) * ease
    cmy = sy + (my - sy) * ease

    ov_draw.line([(sx, sy), (cmx, cmy), (cx, cy)], fill=(10, 14, 24, af), width=9)
    ov_draw.line([(sx, sy), (cmx, cmy), (cx, cy)], fill=(accent[0], accent[1], accent[2], af), width=4)
    pulse = 14 + math.sin(t * 14.0) * 5
    ov_draw.ellipse([cx - pulse, cy - pulse, cx + pulse, cy + pulse], outline=(accent[0], accent[1], accent[2], af), width=4)
    ov_draw.ellipse([cx - 7, cy - 7, cx + 7, cy + 7], fill=(255, 255, 255, af))


def draw_scene_frame(t: float, is_speaking: bool, car_color: tuple, depth_color: tuple, scene: dict) -> bytes:
    stype = scene.get("type", "chase")
    elapsed = max(0.0, t - scene["start"])

    base = Image.new("RGBA", (W, H), (11, 16, 30, 255))
    draw = ImageDraw.Draw(base)
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)

    bob = math.sin(t * 16.0) * 4.0
    light_roof = tuple(min(255, c + 30) for c in car_color) + (255,)

    if stype == "impact":
        # SAHNE 4: Anime / Manga Radial Impact Arka Planı
        draw.rectangle([0, 0, W, H], fill=(26, 8, 16, 255))
        cx, cy = W // 2, 1080
        num_rays = 36
        rot = t * 1.4
        for r_idx in range(num_rays):
            a0 = rot + r_idx * (2 * math.pi / num_rays)
            a1 = a0 + (math.pi / num_rays) * 0.9
            col = (95, 16, 32, 255) if r_idx % 2 == 0 else (42, 10, 20, 255)
            p1 = (cx + math.cos(a0) * 1600, cy + math.sin(a0) * 1600)
            p2 = (cx + math.cos(a1) * 1600, cy + math.sin(a1) * 1600)
            draw.polygon([(cx, cy), p1, p2], fill=col)

        # Zemin
        draw.rectangle([0, 1460, W, H], fill=(18, 20, 26, 255))
        draw.line([(0, 1460), (W, 1460)], fill=(244, 63, 94, 255), width=6)

        # Kahraman açılı 2.5D GT-R (Ortada büyük)
        dx, dy = -42.0, -32.0
        body_f = [
            (115, 1435 + bob), (120, 1335 + bob), (235, 1322 + bob),
            (345, 1210 + bob), (625, 1210 + bob), (775, 1315 + bob),
            (965, 1340 + bob), (990, 1400 + bob), (968, 1445 + bob), (125, 1445 + bob)
        ]
        body_b = shift_poly(body_f, dx, dy)
        draw.polygon(body_b, fill=depth_color + (255,), outline=(10, 12, 18, 255), width=6)
        draw.polygon([body_f[3], body_f[4], body_b[4], body_b[3]], fill=light_roof, outline=(10, 12, 18, 255), width=4)
        draw.polygon([body_f[5], body_f[6], body_b[6], body_b[5]], fill=light_roof, outline=(10, 12, 18, 255), width=4)
        draw.polygon(body_f, fill=car_color + (255,), outline=(10, 12, 18, 255), width=6)

        win_f = [(365, 1228 + bob), (612, 1228 + bob), (738, 1312 + bob), (305, 1312 + bob)]
        draw.polygon(win_f, fill=(20, 32, 52, 255), outline=(10, 12, 18, 255), width=5)
        draw.polygon([(895, 1348 + bob), (975, 1358 + bob), (970, 1382 + bob), (890, 1374 + bob)], fill=(255, 250, 220, 255))

        for wx, wy in ((260, 1452), (820, 1452)):
            draw.ellipse([wx - 84, wy - 84, wx + 84, wy + 84], fill=(24, 27, 34, 255), outline=(10, 12, 18, 255), width=6)
            draw.ellipse([wx - 52, wy - 52, wx + 52, wy + 52], fill=(185, 195, 210, 255))

        # Tavanda kutlama yapan çöp adam
        roof_y = 1196 + bob
        draw_stickman(draw, t, is_speaking, 495, roof_y - 95, roof_y, 1.05, "celebrate")

        # Ekrana çarpan dev BANNED damgası
        stamp_scale = max(1.0, 1.45 - elapsed * 2.2)
        sx0, sy0, sx1, sy1 = 230, 745, 850, 885
        ov_draw.rounded_rectangle([sx0, sy0, sx1, sy1], radius=18, fill=(225, 29, 72, 235), outline=(255, 255, 255, 255), width=7)
        ov_draw.text((345, 772), "BANNED!", font=FONT_STAMP, fill=(255, 255, 255, 255))

        draw_hud_card(ov_draw, t, scene, 495, 1180 + bob)

    elif stype == "engine":
        # SAHNE 2: Kaput İçi X-Ray Yakın Plan (Motor & Twin-Turbo)
        draw.rectangle([0, 0, W, H], fill=(10, 16, 28, 255))
        # Teknik blueprint ızgara arka plan
        grid_shift = int((t * 140) % 80)
        for gx in range(-80, W + 80, 80):
            draw.line([(gx - grid_shift, 0), (gx - grid_shift, H)], fill=(20, 34, 58, 255), width=2)
        for gy in range(0, H, 80):
            draw.line([(0, gy), (W, gy)], fill=(20, 34, 58, 255), width=2)

        # Yol
        draw.rectangle([0, 1490, W, H], fill=(22, 26, 34, 255))
        road_scroll = (t * 1200) % 300
        for rx in range(-300, W + 300, 300):
            sx = rx - road_scroll
            draw.rectangle([sx, 1650, sx + 170, 1674], fill=(230, 238, 250, 255))

        # Yakınlaştırılmış Ön Yarı + Kaput Kesiti (1.4x Ölçek)
        dx, dy = -48.0, -36.0
        hood_f = [
            (-80, 1450 + bob),
            (-80, 1060 + bob),   # Ön cam / A sütunu
            (220, 1210 + bob),   # Kaput başlangıcı
            (860, 1265 + bob),   # Ön burun
            (920, 1365 + bob),   # Ön tampon
            (885, 1455 + bob),   # Ön splitter
        ]
        hood_b = shift_poly(hood_f, dx, dy)
        draw.polygon(hood_b, fill=depth_color + (255,), outline=(10, 12, 18, 255), width=6)
        draw.polygon([hood_f[2], hood_f[3], hood_b[3], hood_b[2]], fill=light_roof, outline=(10, 12, 18, 255), width=5)
        draw.polygon(hood_f, fill=car_color + (255,), outline=(10, 12, 18, 255), width=6)

        # X-Ray Açık Kaput Penceresi (İçeride RB26DETT ve Dönen Twin-Turbo!)
        xray = [(240, 1235 + bob), (810, 1282 + bob), (795, 1418 + bob), (240, 1418 + bob)]
        draw.polygon(xray, fill=(10, 20, 36, 255), outline=(56, 189, 248, 255), width=6)

        # RB26 Inline-6 Silindir Kapağı
        draw.rounded_rectangle([275, 1272 + bob, 575, 1392 + bob], radius=14, fill=(65, 78, 98, 255), outline=(150, 175, 205, 255), width=4)
        for cyl in range(6):
            cx_b = 302 + cyl * 44
            pulse_c = int(160 + 95 * math.sin(t * 32.0 + cyl))
            draw.ellipse([cx_b, 1295 + bob, cx_b + 28, 1323 + bob], fill=(pulse_c, 80, 45, 255), outline=(255, 220, 150, 255), width=2)

        # İki Adet Dönen Turbo Salyangozu + Boost Akışı
        spin_t = t * 38.0
        for idx_t, (tx_c, ty_c) in enumerate(((655, 1315 + bob), (735, 1355 + bob))):
            draw.ellipse([tx_c - 42, ty_c - 42, tx_c + 42, ty_c + 42], fill=(235, 85, 35, 255), outline=(255, 215, 110, 255), width=4)
            draw.ellipse([tx_c - 22, ty_c - 22, tx_c + 22, ty_c + 22], fill=(25, 32, 46, 255))
            for blade in range(6):
                ang = spin_t + blade * (math.pi / 3)
                draw.line(
                    [(tx_c, ty_c), (tx_c + math.cos(ang) * 20, ty_c + math.sin(ang) * 20)],
                    fill=(56, 189, 248, 255), width=3
                )

        # Boost hava parçacıkları
        for p_i in range(6):
            px = 640 - ((t * 420 + p_i * 60) % 340)
            py = 1350 + bob + math.sin(t * 12.0 + p_i) * 14
            draw.ellipse([px - 5, py - 5, px + 5, py + 5], fill=(56, 189, 248, 255))

        # Yakın plan ön tekerlek
        wx, wy = 665, 1468 + bob * 0.3
        draw.ellipse([wx - 115, wy - 115, wx + 115, wy + 115], fill=(14, 16, 22, 255))
        draw.ellipse([wx - 102, wy - 102, wx + 102, wy + 102], fill=(26, 29, 36, 255), outline=(10, 12, 16, 255), width=6)
        draw.ellipse([wx - 68, wy - 68, wx + 68, wy + 68], fill=(180, 190, 205, 255))
        for s_idx in range(5):
            ang = t * 24.0 + s_idx * (2 * math.pi / 5)
            draw.line([(wx, wy), (wx + math.cos(ang) * 62, wy + math.sin(ang) * 62)], fill=(35, 40, 50, 255), width=9)

        # Kaputun hemen üstünde/gerisinde eğilip turboları gösteren çöp adam
        roof_y = 1195 + bob
        draw_stickman(draw, t, is_speaking, 210, roof_y - 105, roof_y, 1.15, "point_engine")
        draw_hud_card(ov_draw, t, scene, 675, 1320 + bob)

    elif stype == "awd":
        # SAHNE 3: Drift & ATTESA E-TS AWD Güç Dağılımı Sahnesi
        draw.rectangle([0, 0, W, H], fill=(10, 22, 28, 255))
        # Çapraz hız çizgileri (viraj/drift dinamiği)
        for i in range(14):
            y_base = (i * 150 + int(t * 950)) % (H + 200) - 100
            draw.line([(0, y_base + 140), (W, y_base - 140)], fill=(18, 44, 52, 255), width=4)

        # Viraj asfaltı ve kırmızı-beyaz apeks kerbi
        draw.polygon([(0, 1240), (W, 1130), (W, H), (0, H)], fill=(24, 28, 34, 255))
        kerb_w = 120
        k_scroll = (t * 1050) % (kerb_w * 2)
        for kx in range(-kerb_w * 2, W + kerb_w * 2, kerb_w):
            sx = kx - k_scroll
            idx = int((kx + kerb_w * 4) // kerb_w)
            col = (225, 45, 45, 255) if idx % 2 == 0 else (240, 244, 250, 255)
            y_k = 1240 - (sx / W) * 110
            draw.polygon([(sx, y_k), (sx + kerb_w, y_k - 12), (sx + kerb_w - 15, y_k + 22), (sx - 15, y_k + 34)], fill=col)

        # Yoğun Lastik Dumanı Bulutları (Arka ve ön tekerleklerden fışkıran)
        for sm_i in range(14):
            prog = ((t * 1.9 + sm_i * 0.14) % 1.0)
            sx = 260 - prog * 280 + math.sin(sm_i * 2.1) * 35
            sy = 1480 - prog * 95 + math.cos(sm_i * 1.7) * 28
            sr = 28 + prog * 68
            alpha_s = int(175 * (1.0 - prog))
            ov_draw.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(215, 228, 240, alpha_s))

        # Hafif yanlamış (drift açılı) 2.5D Skyline
        dx, dy = -54.0, -34.0
        body_f = [
            (150, 1455 + bob), (155, 1360 + bob), (255, 1348 + bob),
            (355, 1242 + bob), (610, 1235 + bob), (750, 1328 + bob),
            (935, 1348 + bob), (960, 1405 + bob), (940, 1448 + bob), (160, 1458 + bob)
        ]
        body_b = shift_poly(body_f, dx, dy)
        draw.polygon(body_b, fill=depth_color + (255,), outline=(10, 12, 18, 255), width=5)
        draw.polygon([body_f[3], body_f[4], body_b[4], body_b[3]], fill=light_roof, outline=(10, 12, 18, 255), width=4)
        draw.polygon([body_f[5], body_f[6], body_b[6], body_b[5]], fill=light_roof, outline=(10, 12, 18, 255), width=4)
        draw.polygon(body_f, fill=car_color + (255,), outline=(10, 12, 18, 255), width=6)

        win_f = [(372, 1258 + bob), (600, 1252 + bob), (716, 1326 + bob), (318, 1334 + bob)]
        draw.polygon(win_f, fill=(20, 32, 52, 255), outline=(10, 12, 18, 255), width=5)

        w1 = (280, 1464 + bob * 0.4)
        w2 = (800, 1452 + bob * 0.4)
        for wx, wy in (w1, w2):
            draw.ellipse([wx - 76, wy - 76, wx + 76, wy + 76], fill=(24, 27, 34, 255), outline=(10, 12, 16, 255), width=5)
            draw.ellipse([wx - 48, wy - 48, wx + 48, wy + 48], fill=(180, 190, 205, 255))
            for s_idx in range(5):
                ang = t * 28.0 + s_idx * (2 * math.pi / 5)
                draw.line([(wx, wy), (wx + math.cos(ang) * 44, wy + math.sin(ang) * 44)], fill=(35, 40, 50, 255), width=7)

        # ATTESA E-TS AWD Parlayan Tork Dağılım Hatları
        mid_hub = (540, 1425 + bob)
        ov_draw.line([w1, mid_hub, w2], fill=(52, 211, 153, 245), width=9)
        ov_draw.ellipse([mid_hub[0] - 18, mid_hub[1] - 18, mid_hub[0] + 18, mid_hub[1] + 18], fill=(255, 255, 255, 255), outline=(52, 211, 153, 255), width=5)
        for wx, wy in (w1, w2):
            ov_draw.ellipse([wx - 84, wy - 84, wx + 84, wy + 84], outline=(52, 211, 153, 250), width=6)

        # Tavanda drift sörfü yapan çöp adam
        roof_y = 1226 + bob
        draw_stickman(draw, t, is_speaking, 490, roof_y - 96, roof_y, 1.0, "surf")
        draw_hud_card(ov_draw, t, scene, w2[0], w2[1])

    else:
        # SAHNE 1 (chase): Geniş Açı Neon Gece Otoyolu & Yürüyen Çöp Adam
        sky_bands = [
            (0, 350, (9, 13, 26, 255)),
            (350, 700, (14, 22, 44, 255)),
            (700, 1050, (22, 34, 66, 255)),
            (1050, 1340, (32, 45, 82, 255)),
        ]
        for y1, y2, col in sky_bands:
            draw.rectangle([0, y1, W, y2], fill=col)

        draw.ellipse([180, 1180, 900, 1460], fill=(45, 65, 115, 255))

        buildings = [
            (0, 160, 260), (150, 140, 340), (280, 180, 230), (450, 150, 390),
            (590, 170, 290), (750, 150, 360), (890, 190, 270), (1070, 160, 320),
            (1220, 150, 250), (1360, 170, 350)
        ]
        city_scroll = (t * 95) % 1520
        horizon_y = 1330
        for bx, bw, bh in buildings:
            for offset in (0, 1520):
                x0 = bx + offset - city_scroll
                x1 = x0 + bw
                if x1 < -50 or x0 > W + 50:
                    continue
                y0 = horizon_y - bh
                draw.rectangle([x0, y0, x1, horizon_y], fill=(16, 22, 38, 255), outline=(28, 38, 62, 255), width=2)
                for wy in range(int(y0 + 24), horizon_y - 25, 36):
                    for wx in range(int(x0 + 18), int(x1 - 18), 32):
                        if (wx + wy) % 3 == 0:
                            draw.rectangle([wx, wy, wx + 10, wy + 16], fill=(95, 130, 190, 255))

        draw.rectangle([0, 1330, W, H], fill=(24, 27, 34, 255))
        kerb_w = 110
        kerb_scroll = (t * 950) % (kerb_w * 2)
        for kx in range(-kerb_w * 2, W + kerb_w * 2, kerb_w):
            sx = kx - kerb_scroll
            idx = int((kx + kerb_w * 4) // kerb_w)
            col = (220, 48, 48, 255) if idx % 2 == 0 else (235, 238, 245, 255)
            draw.polygon([(sx, 1352), (sx + kerb_w, 1352), (sx + kerb_w - 18, 1378), (sx - 18, 1378)], fill=col)

        road_scroll = (t * 1150) % 300
        for rx in range(-300, W + 300, 300):
            sx = rx - road_scroll
            draw.polygon([(sx, 1560), (sx + 160, 1560), (sx + 135, 1582), (sx - 25, 1582)], fill=(235, 240, 250, 255))

        dx, dy = -36.0, -28.0
        draw.ellipse([115, 1515, 955, 1585], fill=(10, 12, 16, 255))
        draw.ellipse([160, 1528, 910, 1568], fill=(35, 95, 195, 255))

        body_f = [
            (145, 1445 + bob), (150, 1355 + bob), (250, 1345 + bob),
            (350, 1245 + bob), (605, 1245 + bob), (745, 1340 + bob),
            (930, 1362 + bob), (955, 1415 + bob), (935, 1455 + bob), (155, 1455 + bob)
        ]
        body_b = shift_poly(body_f, dx, dy)
        draw.polygon(body_b, fill=depth_color + (255,), outline=(12, 15, 22, 255), width=5)
        draw.polygon([body_f[3], body_f[4], body_b[4], body_b[3]], fill=light_roof, outline=(12, 15, 22, 255), width=4)
        draw.polygon([body_f[5], body_f[6], body_b[6], body_b[5]], fill=light_roof, outline=(12, 15, 22, 255), width=4)

        wing_f = [(132, 1352 + bob), (122, 1295 + bob), (218, 1295 + bob), (212, 1348 + bob)]
        wing_b = shift_poly(wing_f, dx, dy)
        draw.polygon([wing_f[1], wing_f[2], wing_b[2], wing_b[1]], fill=light_roof, outline=(12, 15, 22, 255), width=4)
        draw.polygon(wing_f, fill=depth_color + (255,), outline=(12, 15, 22, 255), width=4)

        draw.polygon(body_f, fill=car_color + (255,), outline=(12, 15, 22, 255), width=6)

        win_f = [(368, 1262 + bob), (595, 1262 + bob), (712, 1338 + bob), (315, 1338 + bob)]
        draw.polygon(win_f, fill=(22, 34, 54, 255), outline=(12, 15, 22, 255), width=5)
        draw.line([(485, 1262 + bob), (475, 1338 + bob)], fill=(12, 15, 22, 255), width=8)
        draw.rectangle([715, 1365 + bob, 738, 1378 + bob], fill=(225, 42, 42, 255))

        draw.polygon([(885, 1368 + bob), (942, 1376 + bob), (938, 1396 + bob), (880, 1390 + bob)], fill=(210, 245, 255, 255))
        draw.polygon([(942, 1380 + bob), (W, 1350 + bob), (W, 1465 + bob), (940, 1396 + bob)], fill=(45, 65, 95, 255))
        draw.ellipse([142, 1366 + bob, 166, 1390 + bob], fill=(255, 45, 45, 255))
        draw.ellipse([168, 1366 + bob, 190, 1390 + bob], fill=(255, 65, 65, 255))

        if math.sin(t * 9.0) > 0.65:
            fl = 60 + 25 * math.sin(t * 45.0)
            draw.polygon([(145, 1438 + bob), (145 - fl, 1428 + bob), (145 - fl * 0.6, 1445 + bob), (145 - fl, 1458 + bob)], fill=(255, 145, 30, 255))

        for wx, wy in ((275, 1460 + bob * 0.4), (795, 1460 + bob * 0.4)):
            draw.ellipse([wx - 82, wy - 82, wx + 82, wy + 82], fill=(14, 16, 22, 255))
            draw.ellipse([wx - 72, wy - 72, wx + 72, wy + 72], fill=(26, 29, 36, 255), outline=(10, 12, 16, 255), width=5)
            draw.ellipse([wx - 48, wy - 48, wx + 48, wy + 48], fill=(175, 185, 200, 255))
            draw.pieslice([wx - 40, wy - 40, wx + 40, wy + 40], start=200, end=260, fill=(225, 42, 42, 255))
            for s_idx in range(5):
                ang = t * 22.0 + s_idx * (2 * math.pi / 5)
                draw.line([(wx, wy), (wx + math.cos(ang) * 44, wy + math.sin(ang) * 44)], fill=(35, 40, 50, 255), width=7)

        roof_y = 1232 + bob
        cx_walk = 485 + math.sin(t * 1.5) * 45.0
        draw_stickman(draw, t, is_speaking, cx_walk, roof_y - 98, roof_y, 1.0, "walk")
        draw_hud_card(ov_draw, t, scene, 760, 1345 + bob)

    # Sahne geçişinde kısa impact flaşı
    if elapsed < 0.14:
        flash_alpha = int((1.0 - elapsed / 0.14) * 85)
        ov_draw.rectangle([0, 0, W, H], fill=(255, 255, 255, flash_alpha))

    final_img = Image.alpha_composite(base, overlay).convert("RGB")

    # Sahne geçişlerinde veya darbe anlarında kamera sarsıntısı (Screen Shake)
    shake_dur = 0.35 if scene.get("shake") else 0.18
    if elapsed < shake_dur:
        amp = (18.0 if scene.get("shake") else 8.0) * (1.0 - elapsed / shake_dur)
        sx = int(math.sin(t * 75.0) * amp)
        sy = int(math.cos(t * 62.0) * amp)
        final_img = ImageChops.offset(final_img, sx, sy)

    return final_img.tobytes()


def render_animated_video(audio_path: str, sfx_path: str, ass_path: str, word_events: list, total_duration: float, car_color: tuple, scenes: list):
    depth_color = tuple(max(15, int(c * 0.55)) for c in car_color)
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
        frame_bytes = draw_scene_frame(t, is_speaking, car_color, depth_color, active_scene)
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

    print("1/3 Seslendirme ve altyazı zamanlaması üretiliyor...")
    word_events = await generate_tts_and_ass(
        data["narration"],
        data.get("voice", "en-US-ChristopherNeural"),
        data.get("rate", "+8%"),
        audio_path,
        ass_path
    )

    duration = get_audio_duration(audio_path)
    car_color = tuple(data.get("car_color", [48, 118, 225]))
    scenes = data.get("scenes", [])

    print("2/3 Turbo, whoosh ve darbe ses efektleri sentezleniyor...")
    generate_sfx_track(sfx_path, duration + 0.25, scenes)

    print(f"3/3 Çok sahneli 2.5D animasyon render alınıyor ({duration:.2f} sn)...")
    render_animated_video(audio_path, sfx_path, ass_path, word_events, duration, car_color, scenes)
    print(f"Tamamlandı! Çıktı dosyası: {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
 
