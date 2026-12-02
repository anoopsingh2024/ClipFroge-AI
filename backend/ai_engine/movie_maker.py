#!/usr/bin/env python3
"""Build a chronological, transcript-aware long-form video summary."""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
MUSIC_DIR = BASE_DIR / "music"
PROGRESS_PREFIX = "CLIPFORGE_PROGRESS:"
HARDWARE_TIMEOUT_SECONDS = 24 * 60 * 60
TRANSITION_SECONDS = 0.35
KEYWORDS = {
    "important", "because", "however", "finally", "discovered", "revealed",
    "decided", "remember", "problem", "solution", "truth", "secret",
    "surprise", "impossible", "danger", "love", "death", "future",
    "important", "first", "last", "why", "how", "what happened",
    "incredible", "amazing", "never", "always",
}


def progress(stage, percentage):
    print(
        PROGRESS_PREFIX + json.dumps(
            {"stage": stage, "progress": int(percentage)}, separators=(",", ":")
        ),
        file=sys.stderr,
        flush=True,
    )


def run(command, timeout=HARDWARE_TIMEOUT_SECONDS, capture=True):
    result = subprocess.run(
        command,
        check=False,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if result.returncode:
        detail = result.stderr[-4000:] if result.stderr else "Unknown media tool error."
        raise RuntimeError(detail)
    return result.stdout.strip() if capture else ""


def probe(path, ffprobe):
    raw = run([
        ffprobe, "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(path),
    ])
    data = json.loads(raw)
    video = next(
        (stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"),
        None,
    )
    if not video:
        raise RuntimeError("The uploaded file does not contain a video stream.")
    duration = float(data.get("format", {}).get("duration") or 0)
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    if not math.isfinite(duration) or duration <= 0 or width <= 0 or height <= 0:
        raise RuntimeError("Could not read the source video's duration or dimensions.")
    has_audio = any(stream.get("codec_type") == "audio" for stream in data.get("streams", []))
    audio = next(
        (stream for stream in data.get("streams", []) if stream.get("codec_type") == "audio"),
        None,
    )
    print(
        "[SYNC] "
        f"{path.name}: video_start={float(video.get('start_time') or 0):.6f}s, "
        f"video_fps={video.get('avg_frame_rate', 'unknown')}, "
        f"audio_start={float(audio.get('start_time') or 0) if audio else 0:.6f}s, "
        f"duration={duration:.3f}s",
        file=sys.stderr,
        flush=True,
    )
    return duration, width, height, has_audio, video.get("codec_name"), audio.get("codec_name") if audio else None


def source_fingerprint(path):
    stat = path.stat()
    digest = hashlib.sha256(f"{stat.st_size}:{stat.st_mtime_ns}".encode("ascii"))
    sample_size = 256 * 1024
    with path.open("rb") as source:
        for offset in sorted({0, max(0, stat.st_size // 2 - sample_size // 2), max(0, stat.st_size - sample_size)}):
            source.seek(offset)
            digest.update(source.read(sample_size))
    return digest.hexdigest()


def load_analysis_cache(source, fingerprint):
    metadata_path = source.parent / f".{source.stem}.analysis.json"
    arrays_path = source.parent / f".{source.stem}.analysis.npz"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if metadata.get("fingerprint") != fingerprint:
            return None
        with np.load(arrays_path, allow_pickle=False) as arrays:
            analysis = {
                key: arrays[key].tolist()
                for key in ("energy", "histograms", "motions", "scenes", "faces")
            }
        analysis.update({
            "transcript": metadata["transcript"],
            "language": metadata["language"],
        })
        return analysis
    except (OSError, ValueError, KeyError):
        return None


def save_analysis_cache(source, fingerprint, energy, histograms, motions, scenes, faces, transcript, language):
    suffix = f".{os.getpid()}.tmp"
    metadata_path = source.parent / f".{source.stem}.analysis.json"
    arrays_path = source.parent / f".{source.stem}.analysis.npz"
    metadata_temp = metadata_path.with_name(metadata_path.name + suffix)
    arrays_temp = arrays_path.with_name(arrays_path.name + suffix)
    try:
        with arrays_temp.open("wb") as target:
            np.savez_compressed(
                target,
                energy=np.asarray(energy, dtype=np.float32),
                histograms=np.asarray(histograms, dtype=np.float32),
                motions=np.asarray(motions, dtype=np.float32),
                scenes=np.asarray(scenes, dtype=np.float32),
                faces=np.asarray(faces, dtype=np.float32),
            )
        metadata_temp.write_text(json.dumps({
            "fingerprint": fingerprint,
            "transcript": transcript,
            "language": language,
        }, ensure_ascii=False), encoding="utf-8")
        os.replace(arrays_temp, arrays_path)
        os.replace(metadata_temp, metadata_path)
    finally:
        metadata_temp.unlink(missing_ok=True)
        arrays_temp.unlink(missing_ok=True)


def extract_audio_levels(path, ffmpeg, duration):
    """Read one-second PCM windows from FFmpeg without retaining audio in memory."""
    process = subprocess.Popen(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path),
            "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    levels = []
    bytes_per_second = 8000 * 2
    try:
        while True:
            data = process.stdout.read(bytes_per_second)
            if not data:
                break
            samples = np.frombuffer(data[:len(data) - (len(data) % 2)], dtype=np.int16)
            levels.append(float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) if samples.size else 0.0)
        code = process.wait(timeout=HARDWARE_TIMEOUT_SECONDS)
        if code:
            raise RuntimeError("FFmpeg could not analyze the source audio.")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdout:
            process.stdout.close()
    expected = int(math.ceil(duration))
    return (levels + [0.0] * expected)[:expected]


def build_proxy(path, proxy_path, ffmpeg):
    run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
        "-an", "-vf", "fps=1,scale=480:270:force_original_aspect_ratio=decrease",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "32",
        "-threads", "2", "-pix_fmt", "yuv420p", str(proxy_path),
    ])


def analyze_proxy(proxy_path):
    capture = cv2.VideoCapture(str(proxy_path), cv2.CAP_FFMPEG)
    if not capture.isOpened():
        raise RuntimeError("Could not open the low-resolution scene-analysis proxy.")
    cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    face_detector = cv2.CascadeClassifier(str(cascade_path)) if cascade_path.is_file() else None
    histograms, motions, face_presence = [], [], []
    previous = None
    frame_index = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            small = cv2.resize(frame, (96, 54), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            histogram = cv2.calcHist([gray], [0], None, [16], [0, 256]).flatten()
            histogram /= max(1.0, float(histogram.sum()))
            histograms.append(histogram.astype(np.float32))
            motions.append(float(cv2.absdiff(gray, previous).mean()) if previous is not None else 0.0)
            previous = gray
            if face_detector is not None and frame_index % 4 == 0:
                face_count = len(face_detector.detectMultiScale(
                    gray, scaleFactor=1.15, minNeighbors=4, minSize=(12, 12)
                ))
            else:
                face_count = 0
            face_presence.append(min(1.0, face_count / 2.0))
            frame_index += 1
    finally:
        capture.release()
    if not histograms:
        raise RuntimeError("The source video contains no decodable frames.")

    scene_changes = [0.0] * len(histograms)
    for index in range(1, len(histograms)):
        difference = cv2.compareHist(
            histograms[index - 1], histograms[index], cv2.HISTCMP_BHATTACHARYYA
        )
        if difference >= 0.42:
            scene_changes[index] = 1.0
    return histograms, motions, scene_changes, face_presence


def normalize(values):
    if not values:
        return []
    low, high = min(values), max(values)
    if high - low <= 1e-8:
        return [0.0] * len(values)
    return [max(0.0, min(1.0, (value - low) / (high - low))) for value in values]


def transcribe(path, model_name):
    try:
        from faster_whisper import WhisperModel
    except (ImportError, OSError) as error:
        warning = (
            "Speech transcription is unavailable; continuing with visual and audio "
            f"analysis only. {error}"
        )
        print(warning, file=sys.stderr, flush=True)
        return [], "unavailable", warning

    device = "cpu"
    compute_type = "int8"
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            device, compute_type = "cuda", "float16"
    except Exception:
        pass

    try:
        model = WhisperModel(model_name, device=device, compute_type=compute_type)
    except Exception as error:
        if device == "cpu":
            raise RuntimeError(f"Unable to load the speech model: {error}") from error
        progress("Falling back to CPU speech analysis", 34)
        model = WhisperModel(model_name, device="cpu", compute_type="int8")

    segments, info = model.transcribe(
        str(path),
        language=None,
        task="transcribe",
        word_timestamps=False,
        vad_filter=True,
        beam_size=3,
        temperature=0.0,
        condition_on_previous_text=False,
        compression_ratio_threshold=2.4,
        no_speech_threshold=0.6,
    )
    transcript = []
    for segment in segments:
        text = segment.text.strip()
        if text and segment.end > segment.start:
            transcript.append({
                "start": float(segment.start),
                "end": float(segment.end),
                "text": text,
                "words": text.split(),
            })
    return transcript, getattr(info, "language", None) or "unknown", None


def frame_value(values, second):
    index = min(max(0, int(second)), len(values) - 1)
    return values[index]


def candidate_features(start, duration, transcript, energy, motion, scenes, faces, histograms):
    end = start + duration
    dialogue = [
        item for item in transcript
        if item["end"] > start and item["start"] < end
    ]
    words = [word.lower().strip(".,!?;:\"'()[]{}") for item in dialogue for word in item["words"]]
    word_count = len(words)
    unique_ratio = len(set(words)) / max(1, word_count)
    text = " ".join(item["text"].lower() for item in dialogue)
    keyword_count = sum(1 for keyword in KEYWORDS if keyword in text)
    sentence_count = sum(text.count(mark) for mark in ".!?")
    dialogue_coverage = min(1.0, sum(
        max(0.0, min(end, item["end"]) - max(start, item["start"]))
        for item in dialogue
    ) / duration)
    boundary_cuts = sum(
        1 for boundary in (start, end)
        if any(
            item["start"] + 1.0 < boundary < item["end"] - 1.0
            for item in dialogue
        )
    )

    first, last = int(start), max(int(start) + 1, int(math.ceil(end)))
    audio_score = float(np.mean([
        frame_value(energy, second) for second in range(first, last)
    ]))
    motion_score = float(np.mean([
        frame_value(motion, second) for second in range(first, last)
    ]))
    scene_count = sum(
        frame_value(scenes, second) for second in range(first, min(last, len(scenes)))
    )
    face_score = float(np.mean([
        frame_value(faces, second) for second in range(first, last)
    ]))
    proxy_histograms = [
        histograms[index] for index in range(max(0, first), min(last, len(histograms)))
    ]
    signature = np.mean(proxy_histograms, axis=0) if proxy_histograms else np.zeros(16, dtype=np.float32)
    return {
        "start": start,
        "end": end,
        "dialogue": dialogue,
        "wordCount": word_count,
        "dialogueCoverage": dialogue_coverage,
        "boundaryCuts": boundary_cuts,
        "keywordCount": keyword_count,
        "sentenceCount": sentence_count,
        "uniqueRatio": unique_ratio,
        "audio": audio_score,
        "motion": motion_score,
        "scenes": scene_count,
        "faces": face_score,
        "signature": signature,
        "score": 0.0,
    }


def rank_candidates(
    source_duration, target_duration, transcript, energy, motion, scenes, faces, histograms
):
    transition = TRANSITION_SECONDS
    count = max(1, int(math.ceil(target_duration / 30.0)))
    segment_duration = target_duration / count + transition
    latest_start = max(0.0, source_duration - segment_duration)
    step = max(8.0, min(15.0, segment_duration / 3.0))
    starts = list(np.arange(0.0, latest_start + 0.01, step))
    if not starts or latest_start - starts[-1] > 1:
        starts.append(latest_start)

    candidates = [
        candidate_features(
            float(start), segment_duration, transcript, energy, motion, scenes, faces, histograms
        )
        for start in starts
    ]
    audio_scores = normalize([item["audio"] for item in candidates])
    motion_scores = normalize([item["motion"] for item in candidates])
    scene_scores = normalize([item["scenes"] for item in candidates])
    face_scores = normalize([item["faces"] for item in candidates])
    for index, item in enumerate(candidates):
        speech = min(1.0, item["wordCount"] / 75.0)
        semantics = min(1.0, item["keywordCount"] / 3.0) * 0.45
        coherence = min(1.0, item["sentenceCount"] / 4.0) * 0.2
        novelty = min(1.0, item["uniqueRatio"] / 0.65) * 0.15
        dialogue_score = (
            0.55 * speech + semantics + coherence + novelty
        ) * item["dialogueCoverage"]
        item["score"] = (
            0.48 * dialogue_score +
            0.16 * scene_scores[index] +
            0.13 * motion_scores[index] +
            0.10 * audio_scores[index] +
            0.08 * face_scores[index] +
            0.05 * item["dialogueCoverage"] -
            0.08 * item["boundaryCuts"]
        )

    chosen = []
    for bucket in range(count):
        left = source_duration * bucket / count
        right = source_duration * (bucket + 1) / count
        in_bucket = [
            candidate for candidate in candidates
            if left <= candidate["start"] + segment_duration / 2 < right
        ]
        if not in_bucket:
            in_bucket = candidates
        for candidate in sorted(in_bucket, key=lambda item: item["score"], reverse=True):
            candidate_hist = candidate["signature"]
            if any(
                np.dot(candidate_hist, prior["signature"]) /
                max(1e-8, np.linalg.norm(candidate_hist) * np.linalg.norm(prior["signature"]))
                > 0.985
                for prior in chosen
            ):
                continue
            chosen.append(candidate)
            break
        if len(chosen) <= bucket:
            fallback_candidates = [
                candidate for candidate in in_bucket
                if all(abs(candidate["start"] - prior["start"]) > 0.1 for prior in chosen)
            ]
            fallback = max(
                fallback_candidates or candidates,
                key=lambda item: item["score"],
            )
            chosen.append(fallback)
    chosen = sorted(chosen[:count], key=lambda item: item["start"])
    return chosen, segment_duration, transition


def choose_music_track():
    catalog_path = MUSIC_DIR / "catalog.json"
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError("The licensed music catalog is unavailable.")
    for track in catalog:
        filename = track.get("filename")
        license_type = str(track.get("licenseType", "")).upper()
        if (
            isinstance(filename, str)
            and Path(filename).name == filename
            and track.get("commercial_use") is True
            and license_type in {"CC0", "PUBLIC_DOMAIN", "ROYALTY_FREE_COMMERCIAL"}
            and (MUSIC_DIR / filename).is_file()
        ):
            return MUSIC_DIR / filename, {
                "title": track.get("title", Path(filename).stem),
                "licenseType": track["licenseType"],
                "attribution": track.get("attribution", ""),
            }
    raise RuntimeError("No verified, commercially approved music track is available.")


def make_filter_graph(
    count, segment_duration, transition, width, height, has_audio, audio_mode, music_index,
    target, editing_style="clean",
):
    style_filter = {
        "clean": "eq=contrast=1.03:saturation=1.04:brightness=0.003",
        "cinematic": (
            "eq=contrast=1.08:saturation=1.05:gamma=0.99,"
            "colorbalance=rs=0.025:bs=-0.018"
        ),
        "social": "eq=contrast=1.08:saturation=1.16:gamma=1.01",
    }[editing_style]
    graph = []
    for index in range(count):
        graph.append(
            f"[{index}:v:0]fps=30,scale={width}:{height},setsar=1,"
            f"{style_filter},format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[v{index}]"
        )
        if audio_mode != "licensed-music":
            if audio_mode == "original" and has_audio:
                graph.append(
                    f"[{index}:a:0]aresample=48000:async=1:first_pts=0,"
                    f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"atrim=duration={segment_duration:.6f},"
                    f"asetpts=PTS-STARTPTS[a{index}]"
                )
            else:
                graph.append(
                    f"anullsrc=r=48000:cl=stereo,atrim=duration={segment_duration:.6f},"
                    f"asetpts=PTS-STARTPTS[a{index}]"
                )

    current_video, current_audio = "v0", "a0"
    offset = segment_duration - transition
    for index in range(1, count):
        next_video = f"vx{index}"
        next_audio = f"ax{index}"
        graph.append(
            f"[{current_video}][v{index}]xfade=transition=fade:"
            f"duration={transition:.6f}:offset={offset:.6f}[{next_video}]"
        )
        if audio_mode != "licensed-music":
            graph.append(
                f"[{current_audio}][a{index}]acrossfade=d={transition:.6f}:"
                f"c1=tri:c2=tri[{next_audio}]"
            )
            current_audio = next_audio
        current_video = next_video
        offset += segment_duration - transition

    graph.append(
        f"[{current_video}]trim=duration={target:.6f},setpts=PTS-STARTPTS,"
        f"fade=t=in:st=0:d=1,fade=t=out:st={max(0, target - 1):.6f}:d=1[vout]"
    )
    if audio_mode == "licensed-music":
        graph.append(
            f"[{music_index}:a:0]aresample=48000:async=1:first_pts=0,volume=0.18,"
            f"atrim=duration={target:.6f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=1,afade=t=out:st={max(0, target - 1):.6f}:d=1[aout]"
        )
    else:
        graph.append(
            f"[{current_audio}]atrim=duration={target:.6f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=1,afade=t=out:st={max(0, target - 1):.6f}:d=1[aout]"
        )
    return ";".join(graph)


def render(
    source, output, clips, segment_duration, transition, width, height, has_audio,
    audio_mode, quality, ffmpeg, target, editing_style,
):
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    for clip in clips:
        command.extend([
            "-ss", f"{clip['start']:.6f}",
            "-t", f"{segment_duration:.6f}",
            "-i", str(source),
        ])

    music = None
    music_metadata = None
    music_index = len(clips)
    if audio_mode == "licensed-music":
        music, music_metadata = choose_music_track()
        command.extend(["-stream_loop", "-1", "-i", str(music)])

    graph = make_filter_graph(
        len(clips), segment_duration, transition, width, height, has_audio,
        audio_mode, music_index, target, editing_style
    )
    command.extend([
        "-filter_complex", graph, "-map", "[vout]", "-map", "[aout]",
        "-t", f"{target:.6f}",
        "-threads", "0",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "-pix_fmt", "yuv420p",
    ])

    encoder_listing = subprocess.run(
        [ffmpeg, "-hide_banner", "-encoders"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    ).stdout
    encoders = ["libx264"]
    for candidate in ("h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox"):
        if candidate in encoder_listing:
            encoders.insert(0, candidate)
            break

    used_encoder = "libx264"
    last_error = None
    for encoder in encoders:
        current = list(command)
        if encoder == "libx264":
            current.extend([
                "-c:v", encoder,
                "-preset", "medium" if quality == "high" else "veryfast",
                "-crf", "18" if quality == "high" else "21",
            ])
        elif encoder == "h264_nvenc":
            current.extend([
                "-c:v", encoder, "-preset", "p4",
                "-cq:v", "18" if quality == "high" else "21", "-b:v", "0",
            ])
        elif encoder == "h264_qsv":
            current.extend([
                "-c:v", encoder,
                "-preset", "slow" if quality == "high" else "veryfast",
                "-global_quality", "18" if quality == "high" else "21",
            ])
        else:
            current.extend([
                "-c:v", encoder,
                "-b:v", "10M" if quality == "high" else "6M",
            ])
        current.append(str(output))
        try:
            run(current, capture=False)
            used_encoder = encoder
            break
        except RuntimeError as error:
            last_error = error
            output.unlink(missing_ok=True)
            if encoder != "libx264":
                progress("Hardware encoding unavailable; falling back to CPU", 90)
    else:
        raise RuntimeError(f"FFmpeg encoding failed: {last_error}")

    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError("FFmpeg did not create the final movie.")
    return music_metadata, used_encoder


def make_movie(args):
    started = time.monotonic()
    source = Path(args.input).resolve()
    output = Path(args.output).resolve()
    if not source.is_file():
        raise RuntimeError("Uploaded source video is unavailable.")
    duration, source_width, source_height, has_audio, _, _ = probe(source, args.ffprobe)
    target = float(args.duration_minutes * 60)
    if duration < target:
        raise RuntimeError(
            f"Source video is {duration / 60:.1f} minutes long; it must be at least "
            f"{args.duration_minutes} minutes for this output duration."
        )

    work_dir = output.parent / f".{output.stem}-work"
    work_dir.mkdir(parents=True, exist_ok=True)
    proxy = work_dir / "analysis-proxy.mp4"
    fingerprint = source_fingerprint(source)
    cached = load_analysis_cache(source, fingerprint)
    transcript_warning = None
    analysis_mode = getattr(args, "analysis_mode", "fast_visual")
    editing_style = getattr(args, "editing_style", "clean")
    if cached:
        progress("Reusing cached full-video analysis", 72)
        energy = cached["energy"]
        histograms = cached["histograms"]
        motions = cached["motions"]
        scenes = cached["scenes"]
        faces = cached["faces"]
        transcript = cached["transcript"]
        language = cached["language"]
        if language == "unavailable":
            transcript_warning = (
                "Speech transcription is unavailable; using visual and audio analysis only."
            )
        elif language == "skipped_fast_visual":
            transcript_warning = "Fast visual mode skipped full speech transcription."
        if (
            has_audio and analysis_mode == "transcript_aware" and
            language in {"unavailable", "skipped_fast_visual"}
        ):
            model_name = os.environ.get("CLIPFORGE_WHISPER_MODEL", "small").strip() or "small"
            transcript, language, transcript_warning = transcribe(source, model_name)
            if language not in {"unavailable", "skipped_fast_visual"}:
                save_analysis_cache(
                    source, fingerprint, energy, histograms, motions, scenes, faces,
                    transcript, language
                )
    else:
        progress("Creating low-resolution scene-analysis proxy", 5)
        build_proxy(source, proxy, args.ffmpeg)

        progress("Detecting scenes, motion, and faces", 18)
        histograms, motions, scenes, faces = analyze_proxy(proxy)
        progress("Analyzing full-length audio intensity", 26)
        energy = extract_audio_levels(source, args.ffmpeg, duration) if has_audio else [0.0] * int(math.ceil(duration))

        progress(
            "Transcribing dialogue across the complete source"
            if analysis_mode == "transcript_aware"
            else "Fast mode: skipping speech transcription",
            32
        )
        model_name = os.environ.get("CLIPFORGE_WHISPER_MODEL", "small").strip() or "small"
        if has_audio and analysis_mode == "transcript_aware":
            transcript, language, transcript_warning = transcribe(source, model_name)
        elif has_audio:
            transcript, language = [], "skipped_fast_visual"
            transcript_warning = "Fast visual mode skipped full speech transcription."
        else:
            transcript, language = [], "none"
        save_analysis_cache(
            source, fingerprint, energy, histograms, motions, scenes, faces, transcript, language
        )
    progress(
        "Ranking context, dialogue, scenes, and repetition"
        if language not in {"unavailable", "skipped_fast_visual", "none"}
        else "Ranking visual and audio highlights",
        72
    )
    clips, segment_duration, transition = rank_candidates(
        duration, target, transcript, energy, motions, scenes, faces, histograms
    )
    if not clips:
        raise RuntimeError("No usable scenes were found in the uploaded video.")

    signals = [
        "sceneChanges", "visualMotion", "facePresence",
        "audioIntensity", "duplicateSceneSimilarity",
    ]
    if language not in {"unavailable", "skipped_fast_visual", "none"}:
        signals[:0] = ["fullLengthTranscript", "dialogueDensity", "contextKeywords"]

    width, height = source_width, source_height
    scale = min(1.0, 1920 / max(width, height))
    width = max(2, int(width * scale) // 2 * 2)
    height = max(2, int(height * scale) // 2 * 2)
    output.parent.mkdir(parents=True, exist_ok=True)
    progress("Editing selected original-quality scenes", 78)
    music_metadata, video_encoder = render(
        source, output, clips, segment_duration, transition, width, height,
        has_audio, args.audio_mode, args.quality, args.ffmpeg, target, editing_style
    )
    progress("Verifying final MP4 and audio/video duration", 96)
    (
        output_duration, output_width, output_height, output_has_audio,
        output_video_codec, output_audio_codec,
    ) = probe(output, args.ffprobe)
    if abs(output_duration - target) > 1.5:
        raise RuntimeError(
            f"Rendered duration {output_duration:.2f}s is outside the expected "
            f"{target:.0f}s target."
        )
    if not output_has_audio:
        raise RuntimeError("The final MP4 is missing its AAC audio stream.")
    if output_video_codec != "h264" or output_audio_codec != "aac":
        raise RuntimeError("The final movie must use H.264 video and AAC audio.")
    result = {
        "success": True,
        "duration": round(output_duration, 2),
        "requestedDuration": int(target),
        "width": output_width,
        "height": output_height,
        "videoCodec": output_video_codec,
        "audioCodec": output_audio_codec,
        "videoEncoder": video_encoder,
        "language": language,
        "sceneChangesDetected": int(sum(scenes)),
        "selectedScenes": len(clips),
        "audioMode": args.audio_mode,
        "analysisMode": analysis_mode,
        "editingStyle": editing_style,
        "music": music_metadata,
        "analysis": {
            "signals": signals,
            "method": "heuristic transcript and visual ranking; review the summary before publishing",
            "warnings": [transcript_warning] if transcript_warning else [],
        },
        "processingSeconds": round(time.monotonic() - started, 1),
    }
    try:
        proxy.unlink(missing_ok=True)
        work_dir.rmdir()
    except OSError:
        pass
    return result


def main():
    parser = argparse.ArgumentParser(description="Create a chronological AI movie summary.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--duration-minutes", required=True, type=int, choices=[10, 15])
    parser.add_argument("--quality", required=True, choices=["standard", "high"])
    parser.add_argument("--audio-mode", required=True, choices=["original", "muted", "licensed-music"])
    parser.add_argument(
        "--analysis-mode", choices=["fast_visual", "transcript_aware"],
        default="fast_visual"
    )
    parser.add_argument(
        "--editing-style", choices=["clean", "cinematic", "social"],
        default="clean"
    )
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--ffprobe", required=True)
    args = parser.parse_args()
    try:
        ffmpeg_directory = str(Path(args.ffmpeg).resolve().parent)
        os.environ["PATH"] = ffmpeg_directory + os.pathsep + os.environ.get("PATH", "")
        result = make_movie(args)
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        work_dir = Path(args.output).resolve().parent / f".{Path(args.output).stem}-work"
        if work_dir.is_dir():
            import shutil
            shutil.rmtree(work_dir, ignore_errors=True)
        print(json.dumps({"success": False, "error": str(error)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
