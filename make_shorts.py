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
        min_start = resolved[i - 1]["start"] + 1.2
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


def shift_poly(poly: list, dx: float, dy: float) -> list:
    return [(x + dx, y + dy) for x, y in poly]


def lerp_color(c1: tuple, c2: tuple, t: float) -> tuple:
    t = max(0.0, min(1.0, t))
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(len(c1)))


def get_active_scene(t: float, scenes: list) -> dict:
    for sc in scenes:
        if sc["start"] <= t <= sc["end"]:
            return sc
    return scenes[-1] if scenes else {"type": "chase", "start": 0.0, "end": 99.0}


def draw_anime_sky_and_clouds(draw: ImageDraw.ImageDraw, t: float, theme: str):
    """Pürüzsüz anime gökyüzü geçişi, atmosferik ufuk halesi ve katmanlı anime bulutları."""
    horizon_y = 1330
    if theme == "sunset":
        stops = [
            (0.0, (16, 10, 32, 255)),
            (0.35, (64, 20, 56, 255)),
            (0.70, (162, 46, 54, 255)),
            (1.0, (242, 126, 48, 255)),
        ]
        halo_col = (255, 165, 85, 255)
        sun_col = (255, 224, 155, 255)
        cloud_shadow = (92, 30, 54, 255)
        cloud_lit = (255, 178, 118, 255)
    else:
        stops = [
            (0.0, (7, 11, 24, 255)),
            (0.38, (14, 24, 52, 255)),
            (0.74, (24, 42, 86, 255)),
            (1.0, (38, 66, 124, 255)),
        ]
        halo_col = (44, 78, 142, 255)
        sun_col = (195, 222, 255, 255)
        cloud_shadow = (16, 28, 58, 255)
        cloud_lit = (68, 108, 175, 255)

    for y in range(0, horizon_y, 6):
        p = y / horizon_y
        col = stops[-1][1]
        for s_idx in range(len(stops) - 1):
            p0, c0 = stops[s_idx]
            p1, c1 = stops[s_idx + 1]
            if p0 <= p <= p1:
                local_t = (p - p0) / max(1e-5, (p1 - p0))
                col = lerp_color(c0, c1, local_t)
                break
        draw.rectangle([0, y, W, y + 6], fill=col)

    # Atmosferik güneş/ay halesi
    draw.ellipse([140, 1100, 940, 1500], fill=halo_col)
    draw.ellipse([235, 1155, 845, 1465], fill=sun_col)

    # Katmanlı anime bulutları (Makoto Shinkai / Wangan tarzı)
    clouds = [
        (180, 320, 290, 54),
        (760, 410, 340, 62),
        (420, 760, 380, 58),
        (920, 860, 310, 50),
    ]
    for idx, (bx, by, cw, ch) in enumerate(clouds):
        drift = ((t * (18 + idx * 5) + bx) % (W + 460)) - 230
        draw.ellipse([drift - cw * 0.5, by, drift + cw * 0.5, by + ch], fill=cloud_shadow)
        draw.ellipse([drift - cw * 0.36, by - ch * 0.42, drift + cw * 0.24, by + ch * 0.55], fill=cloud_lit)
        draw.ellipse([drift - cw * 0.12, by - ch * 0.56, drift + cw * 0.42, by + ch * 0.45], fill=cloud_lit)


def draw_anime_speed_lines(ov_draw: ImageDraw.ImageDraw, t: float, intensity: float = 1.0, tint: tuple = (210, 240, 255)):
    bands = [
        (250, 405),
        (630, 1020),
        (1610, 1850),
    ]
    streak_idx = 0
    for y_min, y_max in bands:
        span = y_max - y_min
        for k in range(6):
            streak_idx += 1
            speed = 2100.0 + (streak_idx % 4) * 440.0
            cycle_w = W + 640.0
            x_head = W + 250.0 - ((t * speed + streak_idx * 317.0) % cycle_w)
            length = 190.0 + (streak_idx % 5) * 70.0
            y_pos = y_min + ((streak_idx * 73) % max(1, span))
            alpha = int(min(195, (72 + (streak_idx % 4) * 32) * intensity))
            thick = 2 + (streak_idx % 3)
            ov_draw.line(
                [(x_head, y_pos), (x_head + length, y_pos - 4)],
                fill=(tint[0], tint[1], tint[2], alpha),
                width=thick
            )


def draw_supra_mk4(
    draw: ImageDraw.ImageDraw,
    ov_draw: ImageDraw.ImageDraw,
    t: float,
    bob: float,
    surge_x: float,
    car_color: tuple,
    depth_color: tuple,
    wheel_spin_speed: float = 24.0,
    headlight_beam: bool = True,
    dyno_rollers: bool = False,
):
    """3-tonlu anime cel-shading kaplamalı, parlak cam yansımalı Toyota Supra MK4 (A80)."""
    light_roof = tuple(min(255, int(c * 1.28 + 42)) for c in car_color) + (255,)
    rim_highlight = tuple(min(255, int(c * 1.45 + 75)) for c in car_color) + (255,)
    shadow_lower = tuple(max(12, int(c * 0.64)) for c in car_color) + (255,)
    dx, dy = -38.0, -28.0

    raw_body_f = [
        (132, 1450),   # 0: Arka alt tampon
        (124, 1408),   # 1: Arka difüzör üstü
        (134, 1352),   # 2: Arka stop üstü
        (185, 1336),   # 3: Bagaj kapağı tabanı
        (285, 1282),   # 4: Eğimli fastback arka cam ortası
        (388, 1238),   # 5: Tavan başlangıcı
        (548, 1238),   # 6: Tavan bitişi
        (715, 1324),   # 7: Ön cam tabanı
        (845, 1338),   # 8: Uzun kavisli kaput ortası
        (938, 1362),   # 9: Ön far üstü burun
        (974, 1396),   # 10: Yuvarlak ön tampon ucu
        (978, 1435),   # 11: Ön alt lip
        (955, 1455),   # 12: Ön splitter tabanı
    ]
    body_f = shift_poly(raw_body_f, surge_x, bob)
    body_b = shift_poly(body_f, dx, dy)

    draw.polygon(body_b, fill=depth_color + (255,), outline=(12, 15, 22, 255), width=5)
    for idx_a, idx_b in ((3, 4), (4, 5), (5, 6), (6, 7), (7, 8), (8, 9)):
        draw.polygon(
            [body_f[idx_a], body_f[idx_b], body_b[idx_b], body_b[idx_a]],
            fill=light_roof, outline=(12, 15, 22, 255), width=4
        )

    # İkonik Supra MK4 Kavisli Hoop Arka Kanat
    wing_outer_f = shift_poly([
        (146, 1344),
        (134, 1252),
        (228, 1254),
        (256, 1312),
        (230, 1324),
        (210, 1276),
        (158, 1276),
        (168, 1340),
    ], surge_x, bob)
    wing_outer_b = shift_poly(wing_outer_f, dx, dy)
    draw.polygon(
        [wing_outer_f[1], wing_outer_f[2], wing_outer_b[2], wing_outer_b[1]],
        fill=light_roof, outline=(12, 15, 22, 255), width=4
    )
    draw.polygon(wing_outer_f, fill=car_color + (255,), outline=(12, 15, 22, 255), width=5)

    # Ana ön gövde
    draw.polygon(body_f, fill=car_color + (255,), outline=(12, 15, 22, 255), width=6)

    # Anime Cel-Shading Alt Gövde Gölge Katmanı
    lower_shade_poly = shift_poly([
        (130, 1412),
        (974, 1412),
        (976, 1436),
        (954, 1452),
        (134, 1448),
    ], surge_x, bob)
    draw.polygon(lower_shade_poly, fill=shadow_lower)

    # Anime Cel-Shading Üst Omuz & Kaput Parlak Işık Şeridi (Rim Highlight)
    shoulder_glint = shift_poly([
        (188, 1340),
        (292, 1334),
        (696, 1334),
        (845, 1343),
        (934, 1365),
        (928, 1373),
        (842, 1351),
        (694, 1343),
        (290, 1343),
        (186, 1348),
    ], surge_x, bob)
    draw.polygon(shoulder_glint, fill=rim_highlight)

    # TRD Kaput Hava Kanalları (3'lü karbon/siyah louvers)
    for v_i in range(3):
        vx = 755 + v_i * 26 + surge_x
        vy = 1324 + v_i * 3 + bob
        vent = [
            (vx, vy),
            (vx + 16, vy + 2),
            (vx + 6, vy + 14),
            (vx - 10, vy + 12),
        ]
        draw.polygon(vent, fill=(16, 20, 30, 255), outline=(255, 225, 190, 255), width=1)

    # Supra Eğimli Fastback Yan Camı + Anime Çapraz Cam Parlamaları
    win_f = shift_poly([
        (272, 1322),
        (396, 1254),
        (538, 1254),
        (686, 1322),
    ], surge_x, bob)
    draw.polygon(win_f, fill=(18, 30, 52, 255), outline=(12, 15, 22, 255), width=5)
    glint1 = shift_poly([(374, 1320), (424, 1258), (446, 1258), (396, 1320)], surge_x, bob)
    glint2 = shift_poly([(542, 1320), (582, 1272), (596, 1278), (558, 1320)], surge_x, bob)
    draw.polygon(glint1, fill=(135, 195, 245, 255))
    draw.polygon(glint2, fill=(115, 175, 230, 255))
    draw.line([(508 + surge_x, 1254 + bob), (496 + surge_x, 1322 + bob)], fill=(12, 15, 22, 255), width=9)

    # Arka Çamurluk Yan Hava Girişi (Side Air Scoop)
    scoop = shift_poly([
        (312, 1362),
        (382, 1352),
        (374, 1398),
        (306, 1398),
    ], surge_x, bob)
    draw.polygon(scoop, fill=(16, 22, 34, 255), outline=(12, 15, 22, 255), width=3)

    # Kontrast Yarış Şeridi & Marşpiye (Side Skirt)
    stripe_top = shift_poly([
        (362, 1412),
        (696, 1412),
        (700, 1421),
        (358, 1421),
    ], surge_x, bob)
    stripe_bot = shift_poly([
        (358, 1421),
        (700, 1421),
        (704, 1430),
        (354, 1430),
    ], surge_x, bob)
    draw.polygon(stripe_top, fill=(245, 248, 255, 255))
    draw.polygon(stripe_bot, fill=(18, 22, 32, 255))
    draw.line([(402 + surge_x, 1332 + bob), (402 + surge_x, 1435 + bob)], fill=depth_color + (255,), width=4)
    draw.line([(652 + surge_x, 1332 + bob), (664 + surge_x, 1435 + bob)], fill=depth_color + (255,), width=4)

    # Ön Tampon Geniş Intercooler Ağzı + Metalik Intercooler
    mouth = shift_poly([
        (892, 1412),
        (968, 1412),
        (960, 1444),
        (886, 1444),
    ], surge_x, bob)
    draw.polygon(mouth, fill=(14, 18, 26, 255), outline=(12, 15, 22, 255), width=3)
    draw.rectangle([902 + surge_x, 1418 + bob, 954 + surge_x, 1438 + bob], fill=(155, 175, 198, 255))

    # Supra Çift Mercekli Ön Far Grubu + Anime Yıldız Parlaması
    hl = shift_poly([
        (876, 1362),
        (948, 1374),
        (942, 1396),
        (870, 1386),
    ], surge_x, bob)
    draw.polygon(hl, fill=(215, 245, 255, 255), outline=(12, 15, 22, 255), width=3)
    draw.ellipse([894 + surge_x, 1371 + bob, 910 + surge_x, 1387 + bob], fill=(255, 255, 255, 255))
    draw.ellipse([918 + surge_x, 1375 + bob, 934 + surge_x, 1391 + bob], fill=(255, 255, 255, 255))

    if headlight_beam:
        ov_draw.polygon(
            [(948 + surge_x, 1374 + bob), (W + 80, 1320 + bob), (W + 80, 1495 + bob), (942 + surge_x, 1398 + bob)],
            fill=(185, 235, 255, 68)
        )
        fx, fy = 934 + surge_x, 1383 + bob
        ov_draw.line([(fx - 34, fy), (fx + 34, fy)], fill=(255, 255, 255, 210), width=4)
        ov_draw.line([(fx, fy - 26), (fx, fy + 26)], fill=(255, 255, 255, 210), width=4)

    # Supra Dumanlı Zeminli Yuvarlak Arka Stop Lambaları + Anime Işık İzi
    tl = shift_poly([
        (132, 1358),
        (182, 1358),
        (178, 1388),
        (130, 1388),
    ], surge_x, bob)
    draw.polygon(tl, fill=(24, 16, 22, 255), outline=(12, 15, 22, 255), width=3)
    draw.ellipse([137 + surge_x, 1363 + bob, 155 + surge_x, 1381 + bob], fill=(255, 42, 42, 255))
    draw.ellipse([157 + surge_x, 1363 + bob, 175 + surge_x, 1381 + bob], fill=(255, 55, 55, 255))
    ov_draw.polygon(
        [(130 + surge_x, 1364 + bob), (-40, 1356 + bob), (-40, 1392 + bob), (130 + surge_x, 1384 + bob)],
        fill=(255, 45, 65, 85)
    )

    # Tekerlekler (ve varsa dyno silindirleri)
    for base_wx, wy in ((272, 1460 + bob * 0.35), (805, 1460 + bob * 0.35)):
        wx = base_wx + surge_x
        if dyno_rollers:
            draw.rectangle([wx - 95, 1522, wx + 95, 1565], fill=(65, 75, 92, 255), outline=(15, 18, 24, 255), width=4)
        draw.ellipse([wx - 82, wy - 82, wx + 82, wy + 82], fill=(14, 16, 22, 255))
        draw.ellipse([wx - 72, wy - 72, wx + 72, wy + 72], fill=(26, 29, 36, 255), outline=(10, 12, 16, 255), width=5)
        draw.ellipse([wx - 48, wy - 48, wx + 48, wy + 48], fill=(185, 198, 215, 255))
        draw.pieslice([wx - 40, wy - 40, wx + 40, wy + 40], start=200, end=260, fill=(235, 42, 48, 255))
        for s_idx in range(5):
            ang = t * wheel_spin_speed + s_idx * (2 * math.pi / 5)
            draw.line([(wx, wy), (wx + math.cos(ang) * 44, wy + math.sin(ang) * 44)], fill=(35, 40, 50, 255), width=7)
        if dyno_rollers:
            for sp in range(5):
                spx = wx - 40 - ((t * 360 + sp * 35) % 130)
                spy = 1525 - ((t * 180 + sp * 22) % 65)
                draw.ellipse([spx - 4, spy - 4, spx + 4, spy + 4], fill=(253, 224, 71, 255))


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
        for spread in (-34 * scale, 38 * scale):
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

    draw.line([(hip_x, hy), (sx, sy)], fill=(12, 15, 22, 255), width=max(5, int(17 * scale)))
    draw.line([(hip_x, hy), (sx, sy)], fill=(245, 248, 255, 255), width=max(3, int(10 * scale)))

    gw = math.sin(t * 11.0) * 12 * scale
    if pose == "point_engine":
        r_elb = (sx + 54 * scale, sy + 36 * scale)
        r_hnd = (sx + 114 * scale, sy + 82 * scale + gw * 0.35)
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
    elif pose == "dyno_tune":
        r_elb = (sx + 48 * scale, sy - 28 * scale)
        r_hnd = (sx + 74 * scale, sy - 76 * scale + gw * 0.7)
        l_elb = (sx - 30 * scale, sy + 14 * scale)
        l_hnd = (sx + 18 * scale, sy + 20 * scale)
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


def draw_hud_card(ov_draw: ImageDraw.ImageDraw, t: float, scene: dict, tx: float, ty: float, show_pointer: bool = True):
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

    if not show_pointer:
        return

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
    theme = scene.get("theme", "night")
    elapsed = max(0.0, t - scene["start"])

    base = Image.new("RGBA", (W, H), (11, 16, 30, 255))
    draw = ImageDraw.Draw(base)
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)

    bob = math.sin(t * 16.0) * 4.0
    light_roof = tuple(min(255, c + 30) for c in car_color) + (255,)

    if stype == "impact":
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

        draw.rectangle([0, 1460, W, H], fill=(18, 20, 26, 255))
        draw.line([(0, 1460), (W, 1460)], fill=(244, 63, 94, 255), width=6)

        surge_x = math.sin(elapsed * 3.0) * 6.0
        draw_supra_mk4(
            draw, ov_draw, t, bob, surge_x, car_color, depth_color,
            wheel_spin_speed=14.0, headlight_beam=False, dyno_rollers=False
        )

        roof_y = 1226 + bob
        draw_stickman(draw, t, is_speaking, 470 + surge_x, roof_y - 95, roof_y, 1.05, "celebrate")

        stamp_text = scene.get("stamp", "LEGEND!")
        if stamp_text:
            sx0, sy0, sx1, sy1 = 230, 745, 850, 885
            ov_draw.rounded_rectangle([sx0, sy0, sx1, sy1], radius=18, fill=(225, 29, 72, 235), outline=(255, 255, 255, 255), width=7)
            bbox = ov_draw.textbbox((0, 0), stamp_text.upper(), font=FONT_STAMP)
            tw = bbox[2] - bbox[0]
            ov_draw.text(((W - tw) // 2, 772), stamp_text.upper(), font=FONT_STAMP, fill=(255, 255, 255, 255))

        draw_hud_card(ov_draw, t, scene, 495 + surge_x, 1180 + bob, show_pointer=not bool(stamp_text))

    elif stype == "dyno":
        draw.rectangle([0, 0, W, H], fill=(14, 18, 28, 255))
        for wx in range(60, W, 240):
            draw.rectangle([wx, 220, wx + 180, 1460], fill=(20, 26, 40, 255), outline=(34, 46, 68, 255), width=3)
        draw.rectangle([0, 1460, W, H], fill=(24, 28, 36, 255))

        prog = min(1.0, elapsed / 1.4)
        hp_val = int(276 + (1040 - 276) * (prog ** 0.75) + math.sin(t * 35.0) * 12)
        gx, gy = 855, 885
        ov_draw.ellipse([gx - 125, gy - 125, gx + 125, gy + 125], fill=(12, 18, 32, 235), outline=(52, 211, 153, 255), width=6)
        ov_draw.arc([gx - 102, gy - 102, gx + 102, gy + 102], start=140, end=40, fill=(38, 52, 75, 255), width=14)
        sweep_end = 140 + int(260 * prog)
        ov_draw.arc([gx - 102, gy - 102, gx + 102, gy + 102], start=140, end=sweep_end, fill=(244, 63, 94, 255), width=14)
        ov_draw.text((gx - 68, gy - 26), f"{hp_val}", font=FONT_GAUGE, fill=(255, 255, 255, 255))
        ov_draw.text((gx - 52, gy + 24), "WHP DYNO", font=FONT_TAG, fill=(52, 211, 153, 255))

        surge_x = math.sin(min(1.0, elapsed / 0.8) * math.pi) * 12.0 + math.sin(t * 32.0) * 2.5

        fl_len = 135 + math.sin(t * 48.0) * 45
        ex_x = 134 + surge_x
        draw.polygon([(ex_x, 1435 + bob), (ex_x - fl_len, 1412 + bob), (ex_x - fl_len * 0.7, 1442 + bob), (ex_x - fl_len, 1468 + bob)], fill=(251, 146, 60, 255))
        draw.polygon([(ex_x, 1438 + bob), (ex_x - fl_len * 0.55, 1426 + bob), (ex_x - fl_len * 0.55, 1456 + bob)], fill=(56, 189, 248, 255))

        draw_supra_mk4(
            draw, ov_draw, t, bob, surge_x, car_color, depth_color,
            wheel_spin_speed=36.0, headlight_beam=False, dyno_rollers=True
        )

        roof_y = 1226 + bob
        draw_stickman(draw, t, is_speaking, 468 + surge_x, roof_y - 98, roof_y, 1.0, "dyno_tune")
        draw_hud_card(ov_draw, t, scene, gx - 125, gy)

    elif stype == "engine":
        draw.rectangle([0, 0, W, H], fill=(10, 16, 28, 255))
        grid_shift = int((t * 140) % 80)
        for gx in range(-80, W + 80, 80):
            draw.line([(gx - grid_shift, 0), (gx - grid_shift, H)], fill=(20, 34, 58, 255), width=2)
        for gy in range(0, H, 80):
            draw.line([(0, gy), (W, gy)], fill=(20, 34, 58, 255), width=2)

        draw.rectangle([0, 1490, W, H], fill=(22, 26, 34, 255))
        road_scroll = (t * 1200) % 300
        for rx in range(-300, W + 300, 300):
            sx = rx - road_scroll
            draw.rectangle([sx, 1650, sx + 170, 1674], fill=(230, 238, 250, 255))

        surge_x = math.sin(t * 2.6) * 14.0
        dx, dy = -48.0, -36.0
        hood_f = shift_poly([
            (-110, 1450),
            (-110, 1140),
            (225, 1140),
            (345, 1228),
            (865, 1265),
            (945, 1305),
            (980, 1358),
            (985, 1425),
            (955, 1455),
        ], surge_x, bob)
        hood_b = shift_poly(hood_f, dx, dy)
        draw.polygon(hood_b, fill=depth_color + (255,), outline=(10, 12, 18, 255), width=6)
        draw.polygon([hood_f[1], hood_f[2], hood_b[2], hood_b[1]], fill=light_roof, outline=(10, 12, 18, 255), width=5)
        draw.polygon([hood_f[3], hood_f[4], hood_b[4], hood_b[3]], fill=light_roof, outline=(10, 12, 18, 255), width=5)
        draw.polygon(hood_f, fill=car_color + (255,), outline=(10, 12, 18, 255), width=6)

        draw.polygon([(875 + surge_x, 1295 + bob), (955 + surge_x, 1312 + bob), (948 + surge_x, 1342 + bob), (868 + surge_x, 1328 + bob)], fill=(215, 245, 255, 255), outline=(10, 12, 18, 255), width=3)
        draw.ellipse([894 + surge_x, 1306 + bob, 914 + surge_x, 1326 + bob], fill=(255, 255, 255, 255))
        draw.ellipse([922 + surge_x, 1312 + bob, 942 + surge_x, 1332 + bob], fill=(255, 255, 255, 255))
        ov_draw.polygon([(955 + surge_x, 1314 + bob), (W + 80, 1265 + bob), (W + 80, 1420 + bob), (948 + surge_x, 1342 + bob)], fill=(185, 235, 255, 68))
        draw.polygon([(885 + surge_x, 1395 + bob), (975 + surge_x, 1395 + bob), (965 + surge_x, 1438 + bob), (878 + surge_x, 1438 + bob)], fill=(14, 18, 26, 255), outline=(10, 12, 18, 255), width=3)

        xray = [(315 + surge_x, 1245 + bob), (840 + surge_x, 1285 + bob), (825 + surge_x, 1418 + bob), (315 + surge_x, 1418 + bob)]
        draw.polygon(xray, fill=(10, 20, 36, 255), outline=(56, 189, 248, 255), width=6)

        draw.rounded_rectangle([340 + surge_x, 1276 + bob, 615 + surge_x, 1392 + bob], radius=14, fill=(65, 78, 98, 255), outline=(150, 175, 205, 255), width=4)
        for cyl in range(6):
            cx_b = 364 + cyl * 40 + surge_x
            pulse_c = int(160 + 95 * math.sin(t * 32.0 + cyl))
            draw.ellipse([cx_b, 1298 + bob, cx_b + 26, 1324 + bob], fill=(pulse_c, 80, 45, 255), outline=(255, 220, 150, 255), width=2)

        spin_t = t * 38.0
        for base_tx, ty_c in ((685, 1316 + bob), (765, 1356 + bob)):
            tx_c = base_tx + surge_x
            draw.ellipse([tx_c - 42, ty_c - 42, tx_c + 42, ty_c + 42], fill=(235, 85, 35, 255), outline=(255, 215, 110, 255), width=4)
            draw.ellipse([tx_c - 22, ty_c - 22, tx_c + 22, ty_c + 22], fill=(25, 32, 46, 255))
            for blade in range(6):
                ang = spin_t + blade * (math.pi / 3)
                draw.line(
                    [(tx_c, ty_c), (tx_c + math.cos(ang) * 20, ty_c + math.sin(ang) * 20)],
                    fill=(56, 189, 248, 255), width=3
                )

        for p_i in range(6):
            px = 670 + surge_x - ((t * 420 + p_i * 60) % 320)
            py = 1352 + bob + math.sin(t * 12.0 + p_i) * 14
            draw.ellipse([px - 5, py - 5, px + 5, py + 5], fill=(56, 189, 248, 255))

        wx, wy = 710 + surge_x, 1468 + bob * 0.3
        draw.ellipse([wx - 115, wy - 115, wx + 115, wy + 115], fill=(14, 16, 22, 255))
        draw.ellipse([wx - 102, wy - 102, wx + 102, wy + 102], fill=(26, 29, 36, 255), outline=(10, 12, 16, 255), width=6)
        draw.ellipse([wx - 68, wy - 68, wx + 68, wy + 68], fill=(180, 190, 205, 255))
        for s_idx in range(5):
            ang = t * 24.0 + s_idx * (2 * math.pi / 5)
            draw.line([(wx, wy), (wx + math.cos(ang) * 62, wy + math.sin(ang) * 62)], fill=(35, 40, 50, 255), width=9)

        roof_y = 1126 + bob
        draw_stickman(draw, t, is_speaking, 130 + surge_x, roof_y - 105, roof_y, 1.15, "point_engine")
        draw_hud_card(ov_draw, t, scene, 710 + surge_x, 1325 + bob)
        draw_anime_speed_lines(ov_draw, t, intensity=1.15, tint=(56, 189, 248))

    else:
        draw_anime_sky_and_clouds(draw, t, theme)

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
                            draw.rectangle([wx, wy, wx + 10, wy + 16], fill=(245, 185, 110, 255) if theme == "sunset" else (95, 130, 190, 255))

        # Wangan Otoyol Çelik Bariyeri & Direkleri
        draw.rectangle([0, 1304, W, 1330], fill=(145, 158, 178, 255), outline=(18, 24, 34, 255), width=3)
        draw.line([(0, 1317), (W, 1317)], fill=(95, 108, 128, 255), width=4)
        post_scroll = (t * 950) % 160
        for px in range(-160, W + 160, 160):
            sx = px - post_scroll
            draw.rectangle([sx, 1296, sx + 14, 1336], fill=(75, 85, 105, 255))

        # Otoyol Aydınlatma Direkleri & Sıcak/Neon Işık Haleleri
        lamp_scroll = (t * 720) % 680
        for lx in range(-340, W + 680, 680):
            sx = lx - lamp_scroll
            draw.rectangle([sx, 980, sx + 14, 1330], fill=(38, 48, 68, 255))
            draw.polygon([(sx, 980), (sx + 135, 955), (sx + 135, 970), (sx, 995)], fill=(52, 65, 90, 255))
            lamp_glow = (255, 190, 95, 75) if theme == "sunset" else (85, 210, 255, 75)
            ov_draw.ellipse([sx + 85, 935, sx + 185, 1015], fill=lamp_glow)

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

        surge_x = math.sin(t * 2.4) * 20.0 + math.sin(t * 7.2) * 4.5

        draw.ellipse([115 + surge_x, 1515, 965 + surge_x, 1585], fill=(10, 12, 16, 255))
        draw.ellipse([160 + surge_x, 1528, 920 + surge_x, 1568], fill=(235, 75, 55, 255) if theme == "sunset" else (35, 95, 195, 255))

        if math.sin(t * 9.0) > 0.65:
            fl = 60 + 25 * math.sin(t * 45.0)
            ex_x = 134 + surge_x
            draw.polygon([(ex_x, 1438 + bob), (ex_x - fl, 1428 + bob), (ex_x - fl * 0.6, 1445 + bob), (ex_x - fl, 1458 + bob)], fill=(255, 145, 30, 255))

        draw_supra_mk4(
            draw, ov_draw, t, bob, surge_x, car_color, depth_color,
            wheel_spin_speed=24.0, headlight_beam=True, dyno_rollers=False
        )

        roof_y = 1226 + bob
        cx_walk = 468 + surge_x + math.sin(t * 1.5) * 28.0
        draw_stickman(draw, t, is_speaking, cx_walk, roof_y - 98, roof_y, 1.0, "walk")
        draw_hud_card(ov_draw, t, scene, 775 + surge_x, 1345 + bob)
        draw_anime_speed_lines(
            ov_draw, t, intensity=1.0,
            tint=(255, 225, 185) if theme == "sunset" else (210, 240, 255)
        )

    if elapsed < 0.14:
        flash_alpha = int((1.0 - elapsed / 0.14) * 85)
        ov_draw.rectangle([0, 0, W, H], fill=(255, 255, 255, flash_alpha))

    final_img = Image.alpha_composite(base, overlay).convert("RGB")

    zoom = 1.0 + min(0.065, elapsed * 0.016)
    inv_z = 1.0 / zoom
    px, py = W * 0.5, H * 0.62

    shake_dur = 0.35 if scene.get("shake") else 0.18
    sx, sy = 0.0, 0.0
    if elapsed < shake_dur:
        amp = (18.0 if scene.get("shake") else 8.0) * (1.0 - elapsed / shake_dur)
        sx = math.sin(t * 75.0) * amp
        sy = math.cos(t * 62.0) * amp

    cx_off = px - (px + sx) * inv_z
    cy_off = py - (py + sy) * inv_z
    final_img = final_img.transform(
        (W, H), Image.AFFINE, (inv_z, 0.0, cx_off, 0.0, inv_z, cy_off), fillcolor=(11, 16, 30)
    )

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

    print("1/3 Seslendirme ve sarı vurgulu tek-satır altyazı üretiliyor...")
    word_events = await generate_tts_and_ass(
        data["narration"],
        data.get("voice", "en-US-ChristopherNeural"),
        data.get("rate", "+10%"),
        audio_path,
        ass_path
    )

    duration = get_audio_duration(audio_path)
    car_color = tuple(data.get("car_color", [220, 42, 48]))
    scenes = resolve_scene_timings(data.get("scenes", []), word_events, duration)

    print("2/3 Dyno, turbo ve darbe ses efektleri sentezleniyor...")
    generate_sfx_track(sfx_path, duration + 0.25, scenes)

    print(f"3/3 v3.0 2.5D Anime Toyota Supra MK4 render alınıyor ({duration:.2f} sn)...")
    render_animated_video(audio_path, sfx_path, ass_path, word_events, duration, car_color, scenes)
    print(f"Tamamlandı! Çıktı dosyası: {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
