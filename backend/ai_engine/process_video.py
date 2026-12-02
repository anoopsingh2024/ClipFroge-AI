import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import wave
import struct
import time
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

# ============================================================
# CLIPFORGE AI - AUTO HIGHLIGHTS + MUSIC + FILTERS + ANIMATION
# ============================================================
BASE_DIR = Path(__file__).resolve().parent.parent
FFMPEG = os.environ.get("CLIPFORGE_FFMPEG", r"C:\ffmpeg\bin\ffmpeg.exe")
FFPROBE = os.environ.get("CLIPFORGE_FFPROBE", r"C:\ffmpeg\bin\ffprobe.exe")
OUTPUT_DIR = BASE_DIR / "outputs"
TEMP_DIR = OUTPUT_DIR / "_analysis"
MUSIC_DIR = BASE_DIR / "music"
MUSIC_CATALOG = MUSIC_DIR / "catalog.json"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
TEMP_DIR.mkdir(parents=True, exist_ok=True)
MUSIC_DIR.mkdir(parents=True, exist_ok=True)

MAX_CLIPS = 10
MIN_CLIP_DURATION = 30.0
MAX_CLIP_DURATION = 60.0
CANDIDATE_STEP = 8.0
MIN_INTEREST_SCORE = float(os.environ.get("CLIPFORGE_MIN_SCORE", "16"))
WHISPER_MODEL_NAME = os.environ.get("CLIPFORGE_WHISPER_MODEL", "small")
PROCESS_DEADLINE = None
MUSIC_SELECTION_COUNTER = 0

EFFECT_INTENSITY = os.environ.get(
    "CLIPFORGE_EFFECT_INTENSITY", "medium"
).strip().lower()
if EFFECT_INTENSITY not in {"low", "medium", "high"}:
    EFFECT_INTENSITY = "medium"

FILTER_PRESETS = {
    "cinematic_teal_orange": (
        "eq=contrast=1.08:saturation=1.05:gamma=0.98,"
        "colorbalance=rs=0.035:gs=0.006:bs=-0.025"
    ),
    "hollywood_warm": (
        "eq=contrast=1.06:saturation=1.04:brightness=0.008:gamma=1.01,"
        "colorbalance=rs=0.035:gs=0.012:bs=-0.018"
    ),
    "dark_cinematic": (
        "eq=contrast=1.12:brightness=-0.035:saturation=0.94:gamma=0.96,"
        "colorbalance=bs=0.025:rs=-0.012"
    ),
    "moody_blue": (
        "eq=contrast=1.08:brightness=-0.018:saturation=0.94:gamma=0.98,"
        "colorbalance=bs=0.055:gs=0.008:rs=-0.025"
    ),
    "film_look": (
        "eq=contrast=1.05:saturation=1.02:gamma=0.99,"
        "curves=all='0/0 0.25/0.21 0.75/0.79 1/1'"
    ),
    "vintage_cinema": (
        "eq=contrast=1.03:saturation=0.84:brightness=0.012:gamma=1.02,"
        "colorbalance=rs=0.035:gs=0.008:bs=-0.025"
    ),
    "dramatic_contrast": (
        "eq=contrast=1.16:saturation=1.03:brightness=-0.012:gamma=0.96"
    ),
    "vibrant": "eq=contrast=1.05:saturation=1.16:gamma=1.01",
    "natural": "eq=contrast=1.02:saturation=1.03:brightness=0.004",
    "warm": (
        "eq=contrast=1.04:saturation=1.03:gamma=1.01,"
        "colorbalance=rs=0.028:gs=0.008:bs=-0.015"
    ),
    "cool": (
        "eq=contrast=1.04:saturation=0.98:gamma=1.01,"
        "colorbalance=bs=0.035:rs=-0.015"
    ),
    "bright": "eq=brightness=0.035:contrast=1.02:gamma=1.02",
    "soft": "eq=contrast=0.96:saturation=0.98:brightness=0.012:gamma=1.02",
    "high_contrast": "eq=contrast=1.14:saturation=1.04:gamma=0.97",
    "rich_colors": "eq=contrast=1.06:saturation=1.12:gamma=1.0",
    "clean_creator": "eq=contrast=1.04:saturation=1.06:brightness=0.006",
    "modern_lifestyle": (
        "eq=contrast=1.05:saturation=1.08:brightness=0.008:gamma=1.01,"
        "colorbalance=rs=0.012:bs=-0.008"
    ),
    "travel_look": "eq=contrast=1.07:saturation=1.10:brightness=0.01:gamma=1.02",
    "professional_portrait": (
        "eq=contrast=1.03:saturation=1.02:brightness=0.006:gamma=1.01,"
        "colorbalance=rs=0.012:gs=0.004:bs=-0.008"
    ),
    "gaming_punchy": "eq=contrast=1.13:saturation=1.15:brightness=0.004:gamma=0.98",
    "retro": (
        "eq=contrast=0.98:saturation=0.82:brightness=0.018:gamma=1.03,"
        "colorbalance=rs=0.045:gs=0.01:bs=-0.03"
    ),
    "vintage": "curves=vintage,eq=contrast=1.02:saturation=0.86:gamma=1.02",
    "dreamy_glow": (
        "eq=brightness=0.012:contrast=0.98:saturation=1.01,"
        "unsharp=5:5:0.22:3:3:0.08"
    ),
    "neon": "eq=contrast=1.12:saturation=1.22:gamma=0.98",
    "black_white": "hue=s=0,eq=contrast=1.08:gamma=0.98",
    "sepia": (
        "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:"
        ".272:.534:.131,eq=contrast=1.03:brightness=0.012"
    ),
    "soft_glow": (
        "eq=brightness=0.018:contrast=0.98:saturation=1.01,"
        "unsharp=5:5:0.18:3:3:0.05"
    ),
    "hdr_style": "eq=contrast=1.12:saturation=1.10:gamma=0.96",
}

EFFECT_PRESETS = {
    "smooth_zoom_in": None,
    "smooth_zoom_out": None,
    "dynamic_punch_in": None,
    "subtle_camera_movement": None,
    "subtle_shake": (
        "crop=iw-8:ih-8:x='4+2*sin(2*PI*t*1.7)':"
        "y='4+2*cos(2*PI*t*1.3)',scale=iw+8:ih+8:flags=lanczos"
    ),
    "flash_transition": "eq=brightness=0.018",
    "fade_in_out": None,
    "cinematic_vignette": "vignette=PI/5",
    "soft_glow": "unsharp=5:5:0.18:3:3:0.05",
    "motion_blur": "tblend=all_mode=average:all_opacity=0.16",
    "rgb_split": "rgbashift=rh=2:bh=-2",
    "light_leak": "eq=brightness=0.012:saturation=1.03",
    "film_grain": "noise=alls=4:allf=t+u",
    "slow_motion": None,
}

INTEREST_WORDS = {
    "amazing", "important", "secret", "why", "how", "best", "worst",
    "never", "always", "mistake", "problem", "solution", "truth",
    "finally", "surprise", "wow", "unbelievable", "incredible",
    "à¤¦à¥‡à¤–à¥‹", "à¤•à¥à¤¯à¥‹à¤‚", "à¤•à¥ˆà¤¸à¥‡", "à¤¸à¤š", "à¤—à¤²à¤¤à¥€", "à¤œà¤°à¥‚à¤°à¥€", "à¤•à¤®à¤¾à¤²",
    "à¤¶à¤¾à¤¨à¤¦à¤¾à¤°", "à¤–à¤¾à¤¸", "à¤§à¥à¤¯à¤¾à¤¨", "à¤…à¤°à¥‡", "à¤µà¤¾à¤¹"
}
MOOD_WORDS = {
    "funny": {"funny", "joke", "laugh", "comedy", "haha", "à¤®à¤œà¥‡à¤¦à¤¾à¤°", "à¤¹à¤‚à¤¸à¥€"},
    "motivational": {"success", "goal", "motivation", "believe", "hard", "work",
                     "à¤®à¥‡à¤¹à¤¨à¤¤", "à¤¸à¤«à¤²à¤¤à¤¾", "à¤®à¤‚à¤œà¤¿à¤²", "à¤¹à¥Œà¤¸à¤²à¤¾"},
    "cinematic": {"amazing", "beautiful", "incredible", "story", "emotional",
                  "à¤–à¥‚à¤¬à¤¸à¥‚à¤°à¤¤", "à¤­à¤¾à¤µà¥à¤•", "à¤•à¤¹à¤¾à¤¨à¥€"},
    "calm": {"peace", "relax", "calm", "nature", "à¤¶à¤¾à¤‚à¤¤à¤¿", "à¤†à¤°à¤¾à¤®", "à¤ªà¥à¤°à¤•à¥ƒà¤¤à¤¿"},
}
HEADLINE_STYLE_CUES = {
    "gaming": (
        "gaming", "gamer", "game", "clutch", "match", "squad", "pubg", "bgmi",
        "free fire", "kill", "win", "rank", "गेम", "मैच", "खेल", "जीत", "क्लच",
    ),
    "funny": (
        "funny", "joke", "laugh", "laughing", "laughed", "comedy", "haha", "lol",
        "मज़ाक", "मजाक", "हंसी", "हँसी", "हंस", "हँस", "फनी",
    ),
    "emotional": (
        "emotional", "emotion", "heart", "love", "miss", "cry", "cried", "tears",
        "family", "mother", "father", "दिल", "प्यार", "याद", "रोया", "आंसू",
        "आँसू", "भावुक",
    ),
    "suspense": (
        "secret", "wait", "what happens", "what happened", "next", "ending",
        "twist", "mystery", "आखिर", "रुको", "राज़", "राज", "आगे", "अंत",
    ),
    "shocking": (
        "unexpected", "suddenly", "shocked", "shock", "surprise", "surprised",
        "unbelievable", "nobody expected", "अचानक", "हैरान", "उम्मीद", "यकीन",
        "क्या हुआ",
    ),
}
HEADLINE_TEMPLATES = {
    "gaming": (
        "भाई, {topic} वाला Game moment देखो! 🔥",
        "ये {topic} वाला clutch तो next level है! 🎮",
        "आखिर {topic} में Game कैसे पलटा? 😳",
        "{topic} का ये move miss मत करना! 🎮🔥",
        "भाई, {topic} पर ऐसा Game पलटेगा? 🤯",
        "ये {topic} वाला round याद रहेगा! 🔥",
    ),
    "funny": (
        "भाई, {topic} वाला scene अलग ही था! 😂",
        "{topic} वाला scene देखकर हंसी नहीं रुकेगी! 🤣",
        "अरे भाई, {topic} में ये क्या कर दिया! 😭😂",
        "{topic} का ये moment पूरा comedy है! 😂",
        "भाई, {topic} वाला scene देखकर हंसी आ गई! 😂",
        "ये {topic} वाला moment तो comedy है! 🤣",
    ),
    "emotional": (
        "{topic} की ये बात दिल छू गई ❤️",
        "भाई, {topic} वाला पल emotional है 🥺",
        "{topic} का ये ज़िक्र दिल के करीब है ❤️",
        "ये {topic} वाली बात सच में खास है 🥺",
        "भाई, {topic} की बात सुनकर दिल भर आया ❤️",
        "{topic} का ये पल यादगार है 🥺",
    ),
    "suspense": (
        "आखिर {topic} में ऐसा क्या है? 😳",
        "रुको ज़रा, {topic} वाला part देखो! 👀",
        "भाई, {topic} का ये राज़ क्या है? 🤯",
        "{topic} के बाद क्या हुआ, अंदाज़ा है? 😱",
        "ये {topic} वाला twist किसी ने सोचा था? 😳",
        "आखिर {topic} का सच क्या निकला? 👀",
    ),
    "shocking": (
        "अरे, {topic} वाला ये पल क्या था! 😱",
        "भाई, {topic} देखकर सब हैरान रह गए! 🤯",
        "किसी को {topic} की उम्मीद नहीं थी! 😳",
        "{topic} वाला ये पल unexpected था! 😱",
        "ये {topic} देख सब बोल उठे—क्या! 🤯",
        "अचानक {topic} में ऐसा कैसे हुआ? 😳",
    ),
    "curiosity": (
        "भाई, {topic} वाला moment miss मत करना! 👀",
        "रुको, {topic} में एक बात खास है! 😳",
        "ये {topic} वाला scene देखने लायक है! 🔥",
        "आखिर {topic} वाली बात क्या है? 🤔",
        "अरे, {topic} पर नज़र रखना भाई! 👀",
        "{topic} का ये moment कुछ अलग है! ✨",
    ),
}
HEADLINE_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "did", "do", "does",
    "for", "from", "got", "he", "her", "him", "his", "i", "in", "into", "is", "it",
    "its", "me", "my", "of", "on", "or", "our", "she", "so", "that", "the", "their",
    "them", "there", "they", "this", "to", "us", "was", "we", "were", "what", "when",
    "where", "which", "who", "with", "you", "your", "एक", "और", "का", "की", "के",
    "को", "में", "पर", "से", "था", "थी", "थे", "है", "हैं", "ये", "यह", "जो", "कि",
    "तो", "ही", "भी", "इस", "उस", "उसने", "उन्होंने", "कर", "करके", "हो", "गया",
}
HEADLINE_TOPIC_PREFERENCES = {
    "gaming": ("clutch", "game", "match", "squad", "kill", "जीत", "खेल", "गेम"),
    "funny": ("मज़ाक", "मजाक", "joke", "फनी", "funny", "scene", "हंसी", "हँसी"),
    "emotional": ("mother", "father", "family", "love", "दिल", "प्यार", "याद", "माँ", "मां"),
    "suspense": ("secret", "mystery", "twist", "ending", "राज़", "राज", "box", "आखिर"),
    "shocking": ("crash", "surprise", "unexpected", "suddenly", "shocked", "shock", "अचानक", "हैरान"),
}
GENERIC_HEADLINES = (
    "भाई, इस scene में कुछ खास है! 👀",
    "ये moment miss मत करना भाई! 🔥",
    "रुको ज़रा, इस scene पर नज़र रखो! 😳",
    "अरे भाई, ये moment देखने लायक है! 👀",
    "इस clip की vibe कुछ अलग है! ✨",
    "भाई, इस part को पूरा देखना! 🤯",
    "ये scene scroll करके मत जाना! 👀",
    "इस moment में कुछ तो खास है! 🔥",
)


def log(message):
    print(message, file=sys.stderr, flush=True)


def configure_stdio():
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def check_deadline():
    if PROCESS_DEADLINE is not None and time.monotonic() >= PROCESS_DEADLINE:
        raise TimeoutError("ClipForge processing time limit reached.")


def run_command(command):
    check_deadline()
    timeout = None if PROCESS_DEADLINE is None else max(1, PROCESS_DEADLINE - time.monotonic())
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("Processing time limit reached during FFmpeg operation.") from exc
    if result.returncode != 0:
        details = result.stderr or result.stdout or "Unknown FFmpeg error"
        raise RuntimeError(details[-7000:])
    return result.stdout


def probe_streams(video_path):
    raw = run_command([
        FFPROBE, "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(video_path)
    ])
    data = json.loads(raw)
    streams = data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise RuntimeError("Input does not contain a video stream.")
    return data, video_stream, any(s.get("codec_type") == "audio" for s in streams)


def get_video_duration(video_path):
    raw = run_command([
        FFPROBE, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)
    ]).strip()
    duration = float(raw)
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("Could not determine video duration.")
    return duration


def read_frame_at_time(capture, seconds):
    capture.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000)
    ok, frame = capture.read()
    if not ok:
        return False, None, seconds
    position_ms = capture.get(cv2.CAP_PROP_POS_MSEC)
    actual_time = position_ms / 1000 if math.isfinite(position_ms) and position_ms > 0 else seconds
    return True, frame, actual_time


def normalized(values):
    if not values:
        return []
    low, high = min(values), max(values)
    if high - low < 1e-9:
        return [0.0] * len(values)
    return [max(0.0, min(1.0, (float(v) - low) / (high - low))) for v in values]


def second_range(start, end, length):
    first = max(0, int(math.floor(start)))
    last = min(length, int(math.ceil(end)))
    return range(first, max(first, last))


def extract_audio_energy(video_path, duration, has_audio):
    count = int(math.ceil(duration))
    if not has_audio:
        return [0.0] * count
    wav_path = TEMP_DIR / (Path(video_path).stem + "_analysis.wav")
    try:
        run_command([
            FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video_path),
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_path)
        ])
        values = []
        with wave.open(str(wav_path), "rb") as wav:
            rate = wav.getframerate()
            for _ in range(count):
                frames = wav.readframes(rate)
                if not frames:
                    values.append(0.0)
                    continue
                usable = len(frames) // 2
                samples = struct.unpack("<" + "h" * usable, frames[:usable * 2])
                values.append(math.sqrt(sum(x * x for x in samples) / max(1, len(samples))))
        return values
    except Exception as exc:
        log("Audio analysis skipped: " + str(exc))
        return [0.0] * count
    finally:
        wav_path.unlink(missing_ok=True)


def analyze_visual_motion(video_path, duration):
    cap = cv2.VideoCapture(str(video_path), cv2.CAP_FFMPEG)
    if not cap.isOpened():
        raise RuntimeError("OpenCV could not open the input video.")
    count = int(math.ceil(duration))
    motion = [0.0] * count
    previous = None
    step = 8 if duration < 600 else 12
    try:
        for sec in range(0, count, step):
            check_deadline()
            ok, frame, actual_time = read_frame_at_time(cap, sec)
            if not ok:
                continue
            gray = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY)
            score = 0.0 if previous is None else float(cv2.absdiff(gray, previous).mean())
            first_bin = max(0, int(actual_time))
            for offset in range(first_bin, min(count, first_bin + step)):
                motion[offset] = score
            previous = gray
    finally:
        cap.release()
    return motion


def detect_scenes(video_path, duration):
    cap = cv2.VideoCapture(str(video_path), cv2.CAP_FFMPEG)
    if not cap.isOpened():
        return []
    step = 8 if duration >= 600 else 5
    previous, markers = None, []
    try:
        for sample_time in range(0, int(math.ceil(duration)), step):
            check_deadline()
            ok, frame, actual_time = read_frame_at_time(cap, sample_time)
            if not ok:
                continue
            gray = cv2.cvtColor(cv2.resize(frame, (96, 54)), cv2.COLOR_BGR2GRAY)
            if previous is not None and cv2.absdiff(gray, previous).mean() > 32:
                markers.append(actual_time)
            previous = gray
    finally:
        cap.release()
    log(f"Scene changes detected: {len(markers)}")
    return markers


def build_timeline(duration, energy, motion, scene_markers):
    bins = int(math.ceil(duration))
    energy_norm = normalized((energy + [0.0] * bins)[:bins])
    motion_norm = normalized((motion + [0.0] * bins)[:bins])
    scene_signal = [0.0] * bins
    for marker in scene_markers:
        idx = int(marker)
        if 0 <= idx < bins:
            scene_signal[idx] = 1.0
            if idx > 0:
                scene_signal[idx - 1] = max(scene_signal[idx - 1], 0.5)
    timeline = []
    for sec in range(bins):
        score = 0.45 * energy_norm[sec] + 0.35 * motion_norm[sec] + 0.20 * scene_signal[sec]
        timeline.append({
            "time": sec, "speech": round(energy_norm[sec], 4),
            "audioEnergy": round(energy_norm[sec], 4),
            "visualMotion": round(motion_norm[sec], 4),
            "sceneChange": round(scene_signal[sec], 4),
            "keywordCue": 0.0, "interest": round(score, 4)
        })

    peak_candidates = []
    for index, row in enumerate(timeline):
        interest = row["interest"]
        if interest < max(0.20, MIN_INTEREST_SCORE / 100):
            continue
        left = [item["interest"] for item in timeline[max(0, index - 2):index]]
        right = [item["interest"] for item in timeline[index + 1:index + 3]]
        neighbors = left + right
        if not neighbors or not (
            interest >= max(neighbors)
            and interest > min(neighbors)
        ):
            continue
        outer = (
            timeline[max(0, index - 5):max(0, index - 2)]
            + timeline[index + 3:index + 6]
        )
        baseline = sorted(item["interest"] for item in outer)
        baseline = baseline[len(baseline) // 2] if baseline else 0.0
        prominence = interest - baseline
        if prominence >= 0.04:
            peak_candidates.append({
                "index": index,
                "interest": interest,
                "prominence": prominence
            })

    accepted_peaks = []
    for candidate in sorted(
        peak_candidates,
        key=lambda item: (item["prominence"], item["interest"]),
        reverse=True
    ):
        if any(abs(candidate["index"] - peak["index"]) < 3 for peak in accepted_peaks):
            continue
        accepted_peaks.append(candidate)

    for peak in accepted_peaks:
        timeline[peak["index"]]["interestPeak"] = True
        timeline[peak["index"]]["peakProminence"] = round(peak["prominence"], 4)
    return timeline


def score_candidates(duration, timeline):
    if duration < MIN_CLIP_DURATION or not timeline:
        return []
    windows = []
    if duration <= MAX_CLIP_DURATION:
        windows = [(0.0, duration)]
    else:
        lengths = [30.0, 35.0, 40.0, 45.0, 50.0, 55.0, 60.0]
        start = 0.0
        while start <= duration - MIN_CLIP_DURATION:
            for length in lengths:
                end = min(duration, start + length)
                if MIN_CLIP_DURATION <= end - start <= MAX_CLIP_DURATION:
                    windows.append((start, end))
            start += CANDIDATE_STEP

    candidates = []
    for start, end in windows:
        rows = [timeline[i] for i in second_range(start, end, len(timeline))]
        if not rows:
            continue
        values = sorted(row["interest"] for row in rows)
        mean_score = sum(values) / len(values)
        peak_score = values[min(len(values) - 1, int(len(values) * 0.75))]
        active_ratio = sum(v >= 0.20 for v in values) / len(values)
        speech_score = sum(r["speech"] for r in rows) / len(rows)
        graph_peaks = [row for row in rows if row.get("interestPeak")]
        graph_peak_score = (
            sum(row["interest"] for row in graph_peaks) / len(graph_peaks)
            if graph_peaks else 0.0
        )
        graph_peak_prominence = (
            sum(row["peakProminence"] for row in graph_peaks) / len(graph_peaks)
            if graph_peaks else 0.0
        )
        graph_peak_bonus = min(
            1.0,
            graph_peak_score + graph_peak_prominence * 0.5
        )
        score = (
            0.50 * mean_score
            + 0.20 * peak_score
            + 0.12 * active_ratio
            + 0.08 * speech_score
            + 0.10 * graph_peak_bonus
        )
        score_percent = score * 100
        if score_percent < MIN_INTEREST_SCORE:
            continue
        candidates.append({
            "start": round(start, 2), "end": round(end, 2),
            "duration": round(end - start, 2), "interestScore": round(score_percent, 1),
            "features": {
                "meanInterest": round(mean_score, 3), "peakInterest": round(peak_score, 3),
                "activeRatio": round(active_ratio, 3), "speech": round(speech_score, 3),
                "timelineGraphPeaks": len(graph_peaks),
                "timelineGraphPeakScore": round(graph_peak_bonus, 3)
            }
        })

    candidates.sort(key=lambda x: x["interestScore"], reverse=True)
    selected = []
    for item in candidates:
        if any(item["start"] < old["end"] + 1.5 and item["end"] > old["start"] - 1.5 for old in selected):
            continue
        selected.append(item)
        if len(selected) >= MAX_CLIPS:
            break
    selected.sort(key=lambda x: x["start"])
    return selected


def transcribe_selected_clips(video_path, clips, has_audio):
    if not has_audio or not clips:
        return [], "none"
    from faster_whisper import WhisperModel

    log(f"Loading Whisper model: {WHISPER_MODEL_NAME}")
    model = WhisperModel(WHISPER_MODEL_NAME, device="cpu", compute_type="int8")
    transcript, language = [], "unknown"
    for index, clip in enumerate(clips, 1):
        check_deadline()
        wav_path = TEMP_DIR / f"{Path(video_path).stem}-clip-{index:02d}.wav"
        try:
            run_command([
                FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                "-ss", str(clip["start"]), "-i", str(video_path),
                "-t", str(clip["duration"]), "-vn", "-ac", "1", "-ar", "16000",
                "-af", "aresample=16000:async=1:first_pts=0",
                "-c:a", "pcm_s16le", str(wav_path)
            ])
            segments, info = model.transcribe(
                str(wav_path),
                language=None,
                task="transcribe",
                word_timestamps=True,
                vad_filter=True,
                vad_parameters={"speech_pad_ms": 200},
                beam_size=5,
                temperature=0.0,
                condition_on_previous_text=True,
                compression_ratio_threshold=2.4,
                log_prob_threshold=-1.0,
                no_speech_threshold=0.6,
            )
            language = getattr(info, "language", None) or language
            for segment in segments:
                words = [{
                    "text": word.word.strip(),
                    "start": float(word.start) + clip["start"],
                    "end": float(word.end) + clip["start"]
                } for word in (segment.words or [])]
                transcript.append({
                    "start": float(segment.start) + clip["start"],
                    "end": float(segment.end) + clip["start"],
                    "text": segment.text.strip(), "words": words
                })
        finally:
            wav_path.unlink(missing_ok=True)
    return transcript, language


def refine_clip_boundaries(clips, transcript, source_duration):
    try:
        padding = float(os.environ.get("CLIPFORGE_SPEECH_PADDING_SECONDS", "0.2"))
    except ValueError as exc:
        raise RuntimeError("CLIPFORGE_SPEECH_PADDING_SECONDS must be between 0 and 1.") from exc
    if not math.isfinite(padding) or not 0 <= padding <= 1:
        raise RuntimeError("CLIPFORGE_SPEECH_PADDING_SECONDS must be between 0 and 1.")

    for clip in clips:
        words = [
            word
            for segment in transcript
            for word in segment.get("words", [])
            if math.isfinite(float(word.get("start", math.nan)))
            and math.isfinite(float(word.get("end", math.nan)))
            and float(word["end"]) > float(word["start"])
            and float(word["end"]) > clip["start"]
            and float(word["start"]) < clip["end"]
        ]
        if not words:
            log(
                f"Speech boundary refinement skipped for "
                f"{clip['start']:.3f}-{clip['end']:.3f}s: no word timestamps."
            )
            continue

        first_word = min(words, key=lambda word: float(word["start"]))
        last_word = max(words, key=lambda word: float(word["end"]))
        start = clip["start"]
        end = clip["end"]
        if float(first_word["start"]) - start <= 0.75:
            start = max(0.0, float(first_word["start"]) - padding)
        if end - float(last_word["end"]) <= 0.75:
            end = min(source_duration, float(last_word["end"]) + padding)

        duration = end - start
        if start < clip["start"] or end > clip["end"]:
            if MIN_CLIP_DURATION <= duration <= MAX_CLIP_DURATION:
                previous = (clip["start"], clip["end"])
                clip["start"], clip["end"] = start, end
                clip["duration"] = duration
                log(
                    f"Speech boundary refinement: "
                    f"{previous[0]:.3f}-{previous[1]:.3f}s -> "
                    f"{start:.3f}-{end:.3f}s "
                    f"(padding={padding:.2f}s; word timestamps)."
                )
            else:
                log(
                    f"Speech boundary refinement skipped: adjusted duration "
                    f"{duration:.3f}s is outside {MIN_CLIP_DURATION:.0f}-"
                    f"{MAX_CLIP_DURATION:.0f}s."
                )


def ass_time(seconds):
    total = max(0, int(round(seconds * 100)))
    return f"{total // 360000}:{(total % 360000) // 6000:02d}:{(total % 6000) // 100:02d}.{total % 100:02d}"


def escape_ass(value):
    return value.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", " ")


def create_ass_captions(
    transcript, clip_start, clip_end, ass_path, width=720, height=1280,
    headline=None, headline_band_height=0
):
    font_size = max(24, round(47 * height / 1280))
    margin = max(24, round(43 * width / 720))
    vertical_margin = max(70, round(220 * height / 1280))
    headline_scale = min(width / 720, height / 1280)
    headline_font_size = max(28, round(48 * headline_scale))
    subscribe_font_size = max(22, round(30 * headline_scale))
    header = r"""[Script Info]
Title: ClipForge AI Captions
ScriptType: v4.00+
WrapStyle: 2
ScaledBorderAndShadow: yes
PlayResX: {width}
PlayResY: {height}
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{font_size},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,{margin},{margin},{vertical_margin},1
Style: ViralHeadline,Noto Sans Devanagari,{headline_font_size},&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,3,2,8,{margin},{margin},0,1
Style: Subscribe,Arial,{subscribe_font_size},&H00D2A6FF,&H00D2A6FF,&H00101010,&H80000000,-1,0,0,0,100,100,1,0,1,2,2,8,{margin},{margin},0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""".format(
        width=width,
        height=height,
        font_size=font_size,
        margin=margin,
        vertical_margin=vertical_margin,
        headline_font_size=headline_font_size,
        subscribe_font_size=subscribe_font_size,
    )
    lines = [header]
    count = 0
    headline_lines = wrap_headline(headline, width, headline_font_size) if headline else []
    if headline_lines:
        headline_height = len(headline_lines) * headline_font_size * 1.25
        subscribe_gap = max(14, round(20 * height / 1280))
        group_height = headline_height + subscribe_gap + subscribe_font_size * 1.3
        if group_height <= headline_band_height:
            headline_y = max(12, round((headline_band_height - group_height) / 2))
            subscribe_y = round(headline_y + headline_height + subscribe_gap)
            lines.append(
                f"Dialogue: 1,{ass_time(0)},{ass_time(clip_end - clip_start)},"
                f"ViralHeadline,,0,0,0,,"
                f"{{\\an8\\pos({width // 2},{headline_y})}}"
                + r"\N".join(escape_ass(line) for line in headline_lines)
            )
            lines.append(
                f"Dialogue: 1,{ass_time(0)},{ass_time(clip_end - clip_start)},"
                f"Subscribe,,0,0,0,,"
                f"{{\\an8\\pos({width // 2},{subscribe_y})}}SUBSCRIBE"
            )
    for segment in transcript:
        words = [w for w in segment.get("words", []) if w["end"] > clip_start and w["start"] < clip_end]
        for offset in range(0, len(words), 4):
            group = words[offset:offset + 4]
            if not group:
                continue
            start = max(group[0]["start"], clip_start) - clip_start
            end = min(group[-1]["end"], clip_end) - clip_start
            if end <= start:
                continue
            parts = []
            for word in group:
                centiseconds = max(1, int((word["end"] - word["start"]) * 100))
                parts.append(rf"{{\kf{centiseconds}}}{escape_ass(word['text'])}")
            caption = r"{\an2\bord5\shad3\fscx88\fscy88\t(0,120,\fscx108\fscy108)\t(120,220,\fscx100\fscy100)}" + " ".join(parts)
            lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Default,,0,0,0,,{caption}")
            count += 1
    ass_path.write_text("\n".join(lines), encoding="utf-8-sig")
    return count


@lru_cache(maxsize=1)
def emoji_font_available():
    matcher = shutil.which("fc-match")
    if not matcher:
        return False
    try:
        result = subprocess.run(
            [matcher, "Noto Color Emoji", "-f", "%{file}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and Path(result.stdout.strip()).is_file()


def remove_unsupported_emoji(value):
    if emoji_font_available():
        return value
    return re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]\ufe0f?", "", value).strip()


def wrap_headline(headline, width, font_size):
    max_characters = max(16, int(width / (font_size * 0.55)))
    lines = []
    current = ""
    for word in headline.split():
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_characters:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    if len(lines) > 2:
        lines = lines[:2]
        lines[-1] = lines[-1].rstrip(".,!?;:-") + "..."
    return lines


def classify_headline_style(text):
    normalized_text = text.casefold()
    scores = {
        style: sum(
            len(re.findall(rf"(?<!\w){re.escape(cue)}(?!\w)", normalized_text))
            for cue in cues
        )
        for style, cues in HEADLINE_STYLE_CUES.items()
    }
    selected = max(scores, key=scores.get)
    return selected if scores[selected] else "curiosity"


def headline_topic(text, style):
    tokens = re.findall(r"[A-Za-z0-9]+|[\u0900-\u097F]+", text)
    token_map = {token.casefold(): token for token in tokens}
    for preferred in HEADLINE_TOPIC_PREFERENCES.get(style, ()):
        if preferred.casefold() in token_map:
            return token_map[preferred.casefold()]
    for token in tokens:
        if token.casefold() not in HEADLINE_STOP_WORDS and len(token) > 2:
            return token
    return ""


def create_viral_headline(transcript, clip, timeline, video_id=""):
    source_text = " ".join(
        segment.get("text", "").strip()
        for segment in transcript
        if segment["end"] > clip["start"] and segment["start"] < clip["end"]
    )
    style = classify_headline_style(source_text)
    seed = hashlib.sha256(
        f"{video_id}|{clip['start']}|{clip['end']}|{source_text}".encode("utf-8")
    ).digest()
    index = int.from_bytes(seed[:4], "big")
    sentences = [
        sentence.strip(" \t\r\n.,!?;:-")
        for sentence in re.split(r"(?<=[.!?])\s+", source_text)
        if sentence.strip()
    ]
    if sentences:
        sentence = max(
            sentences,
            key=lambda item: (
                sum(
                    len(re.findall(rf"(?<!\w){re.escape(cue)}(?!\w)", item.casefold()))
                    for cue in HEADLINE_STYLE_CUES.get(style, ())
                ),
                sum(cue in item.casefold() for cue in INTEREST_WORDS),
                min(len(item.split()), 12),
            ),
        )
        topic = headline_topic(sentence, style)
        if topic:
            templates = HEADLINE_TEMPLATES[style]
            headline = templates[index % len(templates)].format(topic=topic)
            return remove_unsupported_emoji(headline), f"transcript:{style}"

    rows = [row for row in timeline if clip["start"] <= row["time"] < clip["end"]]
    motion = sum(row.get("visualMotion", 0.0) for row in rows) / max(1, len(rows))
    fallback_index = index % len(GENERIC_HEADLINES)
    fallback_style = "visual-motion" if motion >= 0.55 else "highlight-context"
    return remove_unsupported_emoji(GENERIC_HEADLINES[fallback_index]), fallback_style


def escape_filter_path(file_path):
    value = str(Path(file_path).resolve()).replace("\\", "/")
    return value.replace(":", r"\:").replace("'", r"\'")


def analyze_profile(video_path):
    cap = cv2.VideoCapture(str(video_path), cv2.CAP_FFMPEG)
    if not cap.isOpened():
        raise RuntimeError("Could not analyze video profile.")
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    samples = []
    sample_count = min(12, max(1, total))
    try:
        for i in range(sample_count):
            pos = int(i * max(total - 1, 0) / max(sample_count - 1, 1))
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            ok, frame = cap.read()
            if ok:
                small = cv2.resize(frame, (160, 90))
                hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                samples.append((float(hsv[:, :, 2].mean()), float(hsv[:, :, 1].mean()), float(gray.std())))
    finally:
        cap.release()
    if samples:
        brightness = sum(x[0] for x in samples) / len(samples)
        saturation = sum(x[1] for x in samples) / len(samples)
        contrast = sum(x[2] for x in samples) / len(samples)
    else:
        brightness, saturation, contrast = 128.0, 100.0, 50.0
    return {
        "width": width, "height": height, "fps": round(fps, 2),
        "brightness": round(brightness, 2), "saturation": round(saturation, 2),
        "contrast": round(contrast, 2)
    }


def choose_visual_treatment(profile, interest_score, mood, editing_style):
    """Choose one restrained grade and a few mood-appropriate effects."""
    brightness = profile["brightness"]
    saturation = profile["saturation"]
    contrast = profile["contrast"]

    if editing_style == "clean":
        filter_name = "clean_creator"
        effects = ["fade_in_out", "smooth_zoom_in"]
    elif editing_style == "social":
        filter_name = "vibrant"
        effects = ["dynamic_punch_in", "light_leak"]
    elif mood == "funny":
        filter_name = "vibrant" if saturation < 125 else "clean_creator"
        effects = ["dynamic_punch_in", "subtle_shake"]
    elif mood == "motivational":
        filter_name = "hollywood_warm" if brightness < 185 else "dramatic_contrast"
        effects = ["smooth_zoom_in", "flash_transition"]
    elif mood == "calm":
        filter_name = "soft" if saturation > 70 else "professional_portrait"
        effects = ["smooth_zoom_in", "fade_in_out", "soft_glow"]
    else:
        filter_name = "cinematic_teal_orange"
        effects = ["smooth_zoom_in", "cinematic_vignette", "film_grain"]

    if brightness < 75:
        filter_name = "bright" if mood == "calm" else "hollywood_warm"
    elif brightness > 220:
        filter_name = "dark_cinematic" if mood == "cinematic" else "natural"
    elif saturation > 180:
        filter_name = "natural"

    if contrast < 28 and "soft_glow" not in effects:
        effects.append("soft_glow")
    if interest_score >= 80 and mood in {"funny", "motivational"}:
        effects.append("dynamic_punch_in")

    if EFFECT_INTENSITY == "low":
        effects = effects[:1]
    elif EFFECT_INTENSITY == "medium":
        effects = effects[:3]
    else:
        effects = effects[:4]

    return filter_name, list(dict.fromkeys(effects))


def build_effect_filters(effect_names, duration, mood):
    """Resolve metadata effect names into safe FFmpeg filters."""
    filters = []
    for name in effect_names:
        if name in {"smooth_zoom_in", "dynamic_punch_in", "smooth_zoom_out", "slow_motion"}:
            continue
        if name == "fade_in_out":
            filters.extend([
                "fade=t=in:st=0:d=0.45",
                f"fade=t=out:st={max(0.45, duration - 0.65):.3f}:d=0.65",
            ])
            continue
        if name == "flash_transition":
            filters.append("eq=brightness=0.018")
            continue
        preset = EFFECT_PRESETS.get(name)
        if preset:
            filters.append(preset)
    if mood == "calm" and "fade_in_out" not in effect_names:
        filters.extend([
            "fade=t=in:st=0:d=0.35",
            f"fade=t=out:st={max(0.35, duration - 0.55):.3f}:d=0.55",
        ])
    return filters


OUTPUT_FORMATS = {
    "9:16": (720, 1280),
    "16:9": (1280, 720),
    "1:1": (1080, 1080),
}


def zoom_expression(mood, effect_names, duration):
    frames = max(1, round(duration * 24))
    progress = f"min(on/{frames},1)"
    amount = 0.045 if mood == "funny" or "dynamic_punch_in" in effect_names else 0.04
    if "smooth_zoom_out" in effect_names:
        return f"1+{amount:.3f}*(0.5+0.5*cos(PI*{progress}))"
    return f"1+{amount:.3f}*(0.5-0.5*cos(PI*{progress}))"


def classify_mood(transcript, clip, timeline):
    text = " ".join(
        seg.get("text", "").lower() for seg in transcript
        if seg["end"] > clip["start"] and seg["start"] < clip["end"]
    )
    tokens = set(text.split())
    for mood in ("funny", "motivational", "cinematic", "calm"):
        if tokens.intersection(MOOD_WORDS[mood]) or any(
            cue in text for cue in MOOD_WORDS[mood] if len(cue) > 3
        ):
            return mood
    rows = [r for r in timeline if clip["start"] <= r["time"] < clip["end"]]
    if not rows:
        return "cinematic"
    avg_motion = sum(r["visualMotion"] for r in rows) / len(rows)
    avg_energy = sum(r["audioEnergy"] for r in rows) / len(rows)
    if avg_motion > 0.55 or avg_energy > 0.60:
        return "motivational"
    if avg_motion < 0.20 and avg_energy < 0.20:
        return "calm"
    return "cinematic"


def is_valid_audio_file(path):
    """Return True only when FFprobe confirms the file has an audio stream."""
    if not path.is_file():
        return False
    try:
        raw = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_type", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15
        )
        return raw.returncode == 0 and "audio" in raw.stdout.lower()
    except Exception as exc:
        log("Music validation failed: " + str(exc))
        return False


def validate_clip_sync(path):
    data, video_stream, has_audio = probe_streams(path)
    if not has_audio:
        log(f"[SYNC] {path.name}: rendered without audio.")
        return
    audio_stream = next(
        stream for stream in data["streams"]
        if stream.get("codec_type") == "audio"
    )
    video_start = float(video_stream.get("start_time") or 0)
    audio_start = float(audio_stream.get("start_time") or 0)
    video_duration = float(
        video_stream.get("duration") or data.get("format", {}).get("duration") or 0
    )
    audio_duration = float(
        audio_stream.get("duration") or data.get("format", {}).get("duration") or 0
    )
    start_delta = abs(video_start - audio_start)
    duration_delta = abs(video_duration - audio_duration)
    log(
        f"[SYNC] {path.name}: video_start={video_start:.6f}s, "
        f"audio_start={audio_start:.6f}s, start_delta={start_delta:.6f}s, "
        f"video_duration={video_duration:.3f}s, "
        f"audio_duration={audio_duration:.3f}s."
    )
    if start_delta > (1 / 24) + 0.02 or duration_delta > 0.12:
        raise RuntimeError(
            f"Rendered audio/video timing differs in {path.name} "
            f"(start delta {start_delta:.3f}s, duration delta {duration_delta:.3f}s)."
        )


def choose_music_track(mood):
    """
    Prefer eligible tracks from catalog.json.
    If no catalog track is eligible, use the user's local motivational.mp3.
    The fallback's license is not assumed; user must verify usage rights.
    """
    allowed = {"CC0", "PUBLIC_DOMAIN", "ROYALTY_FREE_COMMERCIAL"}
    valid = []

    if MUSIC_CATALOG.is_file():
        try:
            catalog = json.loads(MUSIC_CATALOG.read_text(encoding="utf-8-sig"))
            tracks = catalog if isinstance(catalog, list) else catalog.get("tracks", []) if isinstance(catalog, dict) else []
            for item in tracks:
                if not isinstance(item, dict) or item.get("commercial_use") is not True:
                    continue
                license_type = str(item.get("license_type") or item.get("licenseType") or "").upper()
                if license_type not in allowed:
                    continue
                filename = item.get("filename", "")
                if not isinstance(filename, str) or not filename or Path(filename).name != filename:
                    continue
                track_path = MUSIC_DIR / filename
                if not is_valid_audio_file(track_path):
                    log("Catalog music missing or invalid: " + filename)
                    continue
                moods = item.get("moods", item.get("mood", []))
                if isinstance(moods, str):
                    moods = [moods]
                moods = [str(x).strip().lower() for x in moods] if isinstance(moods, list) else []
                valid.append((track_path, item, mood.lower() in moods))
        except Exception as exc:
            log("Music catalog could not be read: " + str(exc))

    global MUSIC_SELECTION_COUNTER
    exact = [entry for entry in valid if entry[2]]
    candidates = exact or valid
    chosen = None
    if candidates:
        offset = MUSIC_SELECTION_COUNTER % len(candidates)
        chosen = [candidates[offset]]
        MUSIC_SELECTION_COUNTER += 1
    if chosen:
        track_path, metadata, _ = chosen[0]
        log(f"Background music selected from catalog: {track_path.name}")
        return track_path, {
            "filename": track_path.name,
            "title": metadata.get("title", track_path.stem),
            "licenseType": metadata.get("license_type") or metadata.get("licenseType"),
            "attribution": metadata.get("attribution", ""),
            "mood": mood,
            "source": "catalog"
        }

    # Local fallback for the file supplied by the user.
    fallback = MUSIC_DIR / "motivational.mp3"
    if is_valid_audio_file(fallback):
        log("Background music selected: motivational.mp3")
        return fallback, {
            "filename": fallback.name,
            "title": "motivational",
            "licenseType": "User-provided; verify usage rights",
            "attribution": "Check the original music license and attribution requirements.",
            "mood": mood,
            "source": "local-fallback"
        }

    log("No valid background music found. Expected music/motivational.mp3 or an eligible catalog track.")
    return None, None


def audio_level(value, name):
    level = float(value)
    if not math.isfinite(level) or not 0 <= level <= 1:
        raise ValueError(f"{name} must be between 0 and 1.")
    return level


def choose_requested_music_track(filename, mood):
    if not filename:
        return choose_music_track(mood)
    if not isinstance(filename, str) or Path(filename).name != filename:
        raise ValueError("Invalid music track filename.")
    allowed = {"CC0", "PUBLIC_DOMAIN", "ROYALTY_FREE_COMMERCIAL"}
    try:
        catalog = json.loads(MUSIC_CATALOG.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("The licensed music catalog could not be read.") from exc
    tracks = catalog if isinstance(catalog, list) else catalog.get("tracks", [])
    for item in tracks:
        if not isinstance(item, dict) or item.get("filename") != filename:
            continue
        license_type = str(item.get("license_type") or item.get("licenseType") or "").upper()
        track_path = MUSIC_DIR / filename
        if item.get("commercial_use") is not True or license_type not in allowed:
            raise ValueError("The selected music track is not approved for commercial use.")
        if not is_valid_audio_file(track_path):
            raise ValueError("The selected music track is missing or invalid.")
        return track_path, {
            "filename": filename,
            "title": item.get("title", track_path.stem),
            "licenseType": item.get("license_type") or item.get("licenseType"),
            "attribution": item.get("attribution", ""),
            "mood": mood,
            "source": "catalog",
        }
    raise ValueError("The selected music track is not in the approved catalog.")


def render_clip(
    input_path, clip, index, transcript, profile, timeline, output_dir, has_audio,
    editing_style, output_format="9:16", voice_volume=0.2, music_volume=0.08,
    music_track=None
):
    stem = Path(input_path).stem
    clip_name = f"{stem}-highlight-{index:02d}.mp4"
    output_path = output_dir / clip_name
    ass_path = output_dir / f"{stem}-highlight-{index:02d}.ass"
    width, height = OUTPUT_FORMATS[output_format]

    mood = classify_mood(transcript, clip, timeline)
    filter_name, effects = choose_visual_treatment(
        profile, clip["interestScore"], mood, editing_style
    )
    music_path, music_info = choose_requested_music_track(music_track, mood)
    headline, headline_source = create_viral_headline(
        transcript, clip, timeline, Path(input_path).name
    )
    source_width = max(1, int(profile.get("width", width)))
    source_height = max(1, int(profile.get("height", height)))
    fit_scale = min(width / source_width, height / source_height)
    fitted_height = source_height * fit_scale
    safe_top_band = max(0, round(
        (height - fitted_height) / 2 - fitted_height * 0.045 / 2
    ))
    has_headline_overlay = bool(headline and safe_top_band >= 180)
    caption_count = create_ass_captions(
        transcript, clip["start"], clip["end"], ass_path, width, height,
        headline, safe_top_band
    )
    duration = float(clip["duration"])
    zoom = zoom_expression(mood, effects, duration)

    foreground_filters = [FILTER_PRESETS[filter_name]]
    foreground_filters.extend(build_effect_filters(effects, duration, mood))
    video_chain = (
        f"[0:v]setpts=PTS-STARTPTS,fps=24,{','.join(foreground_filters)},"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,"
        f"zoompan=z='{zoom}':"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}:fps=24[vbase]"
    )
    filters = []
    if caption_count or has_headline_overlay:
        filters.append(f"ass=filename='{escape_filter_path(ass_path)}'")
    filters.append("format=yuv420p")
    video_chain += ";[vbase]" + ",".join(filters) + "[vout]"

    command = [
        FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", str(clip["start"]), "-i", str(input_path)
    ]
    music_input_index = 1
    if music_path:
        command += ["-stream_loop", "-1", "-i", str(music_path)]
    command += ["-t", str(duration)]

    if has_audio and music_path:
        audio_chain = (
            f"[0:a:0]aresample=44100:async=1:first_pts=0,"
            f"atrim=duration={duration},asetpts=PTS-STARTPTS,"
            f"volume={voice_volume:.3f}[voice];"
            f"[{music_input_index}:a:0]aresample=44100:async=1:first_pts=0,"
            f"atrim=duration={duration},asetpts=PTS-STARTPTS,"
            f"volume={music_volume:.3f},"
            "afade=t=in:st=0:d=1.0,"
            f"afade=t=out:st={max(0.0, duration - 2.0)}:d=2.0[musicin];"
            "[voice]asplit=2[voicekey][voicemix];"
            "[musicin][voicekey]sidechaincompress=threshold=0.03:ratio=4:attack=20:release=250[ducked];"
            "[voicemix][ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
            "alimiter=limit=0.95[aout]"
        )
        command += ["-filter_complex", video_chain + ";" + audio_chain,
                    "-map", "[vout]", "-map", "[aout]"]
    elif has_audio:
        audio_chain = (
            f"[0:a:0]aresample=44100:async=1:first_pts=0,"
            f"atrim=duration={duration},asetpts=PTS-STARTPTS,"
            f"volume={voice_volume:.3f},alimiter=limit=0.95[aout]"
        )
        command += ["-filter_complex", video_chain + ";" + audio_chain,
                    "-map", "[vout]", "-map", "[aout]"]
    elif music_path:
        audio_chain = (
            f"[{music_input_index}:a:0]aresample=44100:async=1:first_pts=0,"
            f"atrim=duration={duration},asetpts=PTS-STARTPTS,"
            f"volume={music_volume:.3f},afade=t=in:st=0:d=1.0,"
            f"afade=t=out:st={max(0.0, duration - 2.0)}:d=2.0,"
            "alimiter=limit=0.95[aout]"
        )
        command += ["-filter_complex", video_chain + ";" + audio_chain,
                    "-map", "[vout]", "-map", "[aout]"]
    else:
        command += ["-filter_complex", video_chain, "-map", "[vout]", "-an"]

    command += [
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24",
        "-r", "24", "-threads", "0", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
        "-movflags", "+faststart", str(output_path)
    ]
    try:
        run_command(command)
    finally:
        ass_path.unlink(missing_ok=True)

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"FFmpeg did not create output clip: {clip_name}")
    validate_clip_sync(output_path)

    return {
        "filename": clip_name, "path": f"/outputs/{clip_name}",
        "duration": clip["duration"], "start": clip["start"], "end": clip["end"],
        "interestScore": clip["interestScore"], "features": clip.get("features", {}),
        "mood": mood, "music": music_info, "captionCount": caption_count,
        "headline": headline if safe_top_band >= 180 else None,
        "headlineSource": headline_source if safe_top_band >= 180 else None,
        "autoEdited": True,
        "framing": f"{output_format}-black-background-with-fitted-video",
        "filter": filter_name,
        "editingStyle": editing_style,
        "outputFormat": output_format,
        "backgroundStyle": "pure-black",
        "backgroundColors": ["#000000"],
        "selectedEffects": effects,
        "effects": effects,
        "backgroundBlur": {
            "enabled": False,
            "color": "#000000",
        },
        "animation": "smooth-keyframed-zoom-on-black-canvas",
        "keyframeAnimation": "ease-in-out-zoom",
        "keyframes": [
            {"time": 0.0, "zoom": 1.0, "x": 0.5, "y": 0.5},
            {"time": round(duration / 2, 3), "zoom": round(1 + (0.0225 if mood == "funny" else 0.02), 4), "x": 0.5, "y": 0.5},
            {"time": round(duration, 3), "zoom": round(1 + (0.045 if mood == "funny" or "dynamic_punch_in" in effects else 0.04), 4), "x": 0.5, "y": 0.5},
        ],
        "audioLevels": {
            "voice": voice_volume,
            "music": music_volume if music_path else 0.0,
            "ducking": bool(has_audio and music_path),
        },
    }


def process_video(
    input_path, analysis_mode="fast_visual", editing_style="clean",
    output_format="9:16", voice_volume=0.2, music_volume=0.08, music_track=None
):
    global PROCESS_DEADLINE
    started = time.monotonic()
    input_path = Path(input_path).resolve()
    if output_format not in OUTPUT_FORMATS:
        raise ValueError("Output format must be 9:16, 16:9 or 1:1.")
    voice_volume = audio_level(voice_volume, "Voice volume")
    music_volume = audio_level(music_volume, "Music volume")

    if not Path(FFMPEG).is_file():
        raise RuntimeError("FFmpeg not found: " + FFMPEG)
    if not Path(FFPROBE).is_file():
        raise RuntimeError("FFprobe not found: " + FFPROBE)
    if not input_path.is_file():
        raise RuntimeError("Input video not found: " + str(input_path))

    source_info, video_stream, has_audio = probe_streams(input_path)
    audio_stream = next(
        (stream for stream in source_info.get("streams", [])
         if stream.get("codec_type") == "audio"),
        None,
    )
    log(
        "Source timing: "
        f"video_start={float(video_stream.get('start_time') or 0):.6f}s, "
        f"fps_avg={video_stream.get('avg_frame_rate', 'unknown')}, "
        f"fps_nominal={video_stream.get('r_frame_rate', 'unknown')}, "
        f"audio_start={float(audio_stream.get('start_time') or 0) if audio_stream else 0:.6f}s."
    )
    duration = get_video_duration(input_path)
    if duration < MIN_CLIP_DURATION:
        raise RuntimeError(f"Source video must be at least {MIN_CLIP_DURATION:.0f} seconds.")

    configured_timeout = os.environ.get("CLIPFORGE_PROCESS_TIMEOUT_SECONDS", "").strip()
    if configured_timeout:
        try:
            budget = int(configured_timeout)
            if budget < 60:
                raise ValueError
        except ValueError as exc:
            raise RuntimeError("CLIPFORGE_PROCESS_TIMEOUT_SECONDS must be an integer >= 60.") from exc
    else:
        budget = max(600, min(3600, int(duration * 1.5)))
    PROCESS_DEADLINE = started + budget

    log(f"Processing {duration:.1f}s video | max clips={MAX_CLIPS} | audio={has_audio}")
    energy = extract_audio_energy(input_path, duration, has_audio)
    motion = analyze_visual_motion(input_path, duration)
    scenes = detect_scenes(input_path, duration)
    profile = analyze_profile(input_path)
    timeline = build_timeline(duration, energy, motion, scenes)
    clips = score_candidates(duration, timeline)

    if not clips:
        raise RuntimeError(
            "No highlight candidates found. Try lowering CLIPFORGE_MIN_SCORE "
            "in backend/.env (for example, CLIPFORGE_MIN_SCORE=10)."
        )

    if analysis_mode == "transcript_aware":
        transcript, language = transcribe_selected_clips(input_path, clips, has_audio)
        refine_clip_boundaries(clips, transcript, duration)
    else:
        transcript, language = [], "fast_visual"
    for clip in clips:
        text_for_clip = " ".join(
            seg.get("text", "") for seg in transcript
            if seg["end"] > clip["start"] and seg["start"] < clip["end"]
        ).lower()
        keyword_hits = sum(1 for word in INTEREST_WORDS if word in text_for_clip)
        clip["features"]["keywordHits"] = keyword_hits
        if keyword_hits:
            clip["interestScore"] = round(min(99.0, clip["interestScore"] + min(8, keyword_hits * 1.5)), 1)

    for row in timeline:
        row["selectedClip"] = any(c["start"] <= row["time"] < c["end"] for c in clips)

    log(f"Selected {len(clips)} highlight(s). Rendering...")
    rendered = []
    for index, clip in enumerate(clips, 1):
        check_deadline()
        log(f"Rendering {index}/{len(clips)}: {clip['start']:.1f}-{clip['end']:.1f}s score={clip['interestScore']}")
        rendered.append(render_clip(
            input_path, clip, index, transcript, profile, timeline, OUTPUT_DIR, has_audio,
            editing_style, output_format, voice_volume, music_volume, music_track
        ))

    check_deadline()
    PROCESS_DEADLINE = None
    return {
        "success": True, "language": language, "duration": round(duration, 2),
        "analysisMode": analysis_mode, "editingStyle": editing_style,
        "outputFormat": output_format,
        "hasAudio": has_audio, "sceneChangesDetected": len(scenes),
        "totalClips": len(rendered), "maxClips": MAX_CLIPS, "clips": rendered,
        "timeline": timeline, "videoProfile": profile,
        "analysis": {
            "signals": [
                "audioEnergy", "visualMotion", "sceneChanges",
                "timelineGraphPeaks", "selectedClip"
            ],
            "minimumInterestScore": MIN_INTEREST_SCORE,
            "background": {"color": "#000000", "blurred": False},
            "effectIntensity": EFFECT_INTENSITY,
            "note": "Heuristic audio/visual highlight ranking; not human-level semantic understanding."
        },
        "filename": rendered[0]["filename"], "clipStart": rendered[0]["start"],
        "clipEnd": rendered[0]["end"],
        "captionCount": sum(item["captionCount"] for item in rendered)
    }


def main():
    configure_stdio()
    parser = argparse.ArgumentParser(description="ClipForge AI video highlight editor")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=False)
    parser.add_argument(
        "--analysis-mode", choices=["fast_visual", "transcript_aware"],
        default="fast_visual"
    )
    parser.add_argument(
        "--editing-style", choices=["clean", "cinematic", "social"],
        default="clean"
    )
    parser.add_argument("--output-format", choices=list(OUTPUT_FORMATS), default="9:16")
    parser.add_argument("--voice-volume", type=float, default=0.2)
    parser.add_argument("--music-volume", type=float, default=0.08)
    parser.add_argument("--music-track")
    args = parser.parse_args()
    try:
        result = process_video(
            args.input, args.analysis_mode, args.editing_style, args.output_format,
            args.voice_volume, args.music_volume, args.music_track
        )
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        log("AI PROCESSING FAILED: " + str(error))
        print(json.dumps({"success": False, "error": str(error)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()

