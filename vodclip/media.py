"""Local media, finite Twitch replay downloads and timestamped speech recognition."""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit


def ffmpeg_path() -> str:
    """Allow an explicit binary, then prefer PATH and fall back to the bundled tool."""
    requested = os.environ.get("FFMPEG_BINARY")
    binary = shutil.which(os.path.expanduser(requested) if requested else "ffmpeg")
    if binary:
        return binary
    if requested:
        raise RuntimeError("FFMPEG_BINARY must point to an executable FFmpeg binary.")
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def probe(source: Path) -> dict:
    """Read container metadata without requiring a separate ffprobe binary."""
    import av

    try:
        with av.open(str(source), metadata_errors="ignore") as container:
            if not container.streams.video or not container.streams.audio:
                raise ValueError("Choose a video file with both a picture and an audio track.")
            video = container.streams.video[0]
            duration = float((container.duration or 0) / av.time_base)
            if not duration and video.duration:
                duration = float(video.duration * video.time_base)
            if not math.isfinite(duration) or duration <= 0 or not video.width or not video.height:
                raise ValueError("This video has no usable duration or frame size.")
            return {
                "duration": duration,
                "width": video.width,
                "height": video.height,
                "fps": float(video.average_rate or video.guessed_rate or 30),
            }
    except av.error.FFmpegError as exc:
        raise ValueError(f"Cannot open {source.name} as a video. Check the file or try MP4.") from exc


def _twitch_target(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    if parts.scheme in ("http", "https") and parts.netloc.lower() in (
        "twitch.tv", "www.twitch.tv", "m.twitch.tv",
    ):
        path = parts.path.rstrip("/")
        if match := re.fullmatch(r"/videos/([0-9]{1,20})", path):
            return "video", match[1]
        if match := re.fullmatch(r"/([A-Za-z0-9_]{1,25})(?:/videos)?", path):
            if match[1].lower() not in ("videos", "directory", "downloads", "search", "settings"):
                return "channel", match[1].lower()
    raise ValueError("Use a Twitch /videos/123456 URL, a Twitch channel URL, or a local video file.")


def _latest_video(ydl, channel: str) -> str:
    listing = ydl.extract_info(
        f"https://www.twitch.tv/{channel}/videos?filter=archives&sort=time", download=False
    )
    first = next(iter(listing.get("entries") or []), None)
    video_id = str((first or {}).get("id", "")).removeprefix("v")
    if not re.fullmatch(r"[0-9]{1,20}", video_id):
        raise ValueError("No public replays found. Try a direct Twitch video link.")
    return video_id


def _snapshot(ydl, info: dict) -> tuple[dict, float, bool]:
    """Freeze a replay's *current* segment list. Never follow a growing stream."""
    if info.get("protocol") not in ("m3u8", "m3u8_native"):
        raise ValueError("Twitch did not provide a downloadable replay playlist.")
    with ydl.urlopen(info["url"]) as response:
        playlist = response.read().decode("utf-8-sig")
    durations = re.findall(r"(?m)^#EXTINF:([0-9]+(?:\.[0-9]+)?)", playlist)
    segments = [s for s in playlist.splitlines() if s.strip() and not s.startswith("#")]
    if not durations or len(durations) != len(segments) or not playlist.startswith("#EXTM3U"):
        raise ValueError("Twitch returned an incomplete replay playlist. Try again later.")
    if re.search(r"(?m)^#EXT-X-MEDIA-SEQUENCE:\s*[1-9]", playlist):
        raise ValueError("Twitch has not made the start of this replay available yet.")
    if re.search(r"(?m)^#EXT-X-(?:SESSION-KEY|KEY|FAXS-CM):", playlist) or info.get("has_drm"):
        raise ValueError("Only unprotected public Twitch replays are supported.")
    complete = "#EXT-X-ENDLIST" in playlist
    if not complete:
        playlist = playlist.rstrip() + "\n#EXT-X-ENDLIST\n"
    # yt-dlp's native HLS downloader consumes this exact list instead of polling
    # a live URL via FFmpeg. Signed media URLs stay in memory only.
    frozen = dict(info, protocol="m3u8_native", is_live=False,
                  hls_media_playlist_data=playlist, live_status="was_live")
    return frozen, sum(map(float, durations)), complete


def _download(ydl, frozen: dict, duration: float, dest: Path, log) -> None:
    """Remux locally so even a bundled FFmpeg with a nonstandard name works."""
    with TemporaryDirectory(dir=dest.parent) as tmp:
        raw = Path(tmp) / "replay.ts"
        finished = Path(tmp) / "replay.mp4"
        success, _ = ydl.dl(str(raw), frozen)
        if not success:
            raise RuntimeError("Twitch download failed. Retry with the direct video URL.")
        log("Preparing the downloaded MP4…")
        result = subprocess.run([
            ffmpeg_path(), "-nostdin", "-v", "error", "-i", str(raw),
            "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
            "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart", str(finished),
        ], capture_output=True)
        if result.returncode:
            raise RuntimeError("FFmpeg could not prepare the replay. " +
                               result.stderr.decode(errors="replace")[-500:])
        if abs(probe(finished)["duration"] - duration) > 2:
            raise RuntimeError("The replay length differs from the playlist. Please retry.")
        finished.replace(dest)


def resolve_source(source: str, folder: Path, *, height: int = 720, log=print) -> Path:
    """Accept an existing file, a public VOD URL or a channel's latest replay."""
    source = str(source).strip()
    if not source:
        raise ValueError("Choose a video file or paste a Twitch URL.")
    if re.match(r"(?i)^(?:www\.|m\.)?twitch\.tv/", source):
        source = "https://" + source
    if "://" not in source:
        path = Path(os.path.expandvars(source)).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Video not found: {path}")
        return path

    kind, name = _twitch_target(source)
    if not isinstance(height, int) or height <= 0:
        raise ValueError("Requested height must be a positive integer.")
    import yt_dlp

    folder = Path(folder).expanduser().resolve()
    folder.mkdir(exist_ok=True, parents=True)
    last_percent = -5

    def progress(status):
        nonlocal last_percent
        if status.get("status") == "downloading" and status.get("fragment_count"):
            percent = 100 * (status.get("fragment_index") or 0) // status["fragment_count"]
            if percent >= last_percent + 5:
                log(f"Downloading Twitch replay… {percent}%")
                last_percent = percent

    opts = {
        "quiet": True, "no_warnings": True, "noprogress": True,
        "extract_flat": "in_playlist", "playlistend": 1,
        "format": f"best[height<={height}]/worst",
        "external_downloader": {"m3u8": "native"},
        "concurrent_fragment_downloads": 4, "skip_unavailable_fragments": False,
        "socket_timeout": 30, "fragment_retries": 4, "progress_hooks": [progress],
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            video_id = _latest_video(ydl, name) if kind == "channel" else name
            stem = f"twitch-{video_id}-{height}p"
            target = folder / f"{stem}.mp4"
            if not target.is_file():
                log(f"Checking Twitch replay {video_id}…")
                info = ydl.extract_info(f"https://www.twitch.tv/videos/{video_id}", download=False)
                frozen, duration, complete = _snapshot(ydl, info)
                if not complete:
                    log(f"In-progress replay. Taking a snapshot of the first {duration:.1f} seconds.")
                    target = folder / f"{stem}-snapshot-{round(duration * 1000)}ms.mp4"
                if not target.is_file():
                    _download(ydl, frozen, duration, target, log)
                    return target
            probe(target)
            log(f"Using saved replay {target.name}.")
            return target
    except yt_dlp.utils.YoutubeDLError as exc:
        raise RuntimeError(
            "Could not fetch this Twitch replay. Check that the video is public, "
            "still available, and your yt-dlp installation is up to date."
        ) from exc


_CHUNK = 300
_OVERLAP = 2


def _audio(source: Path, start: float, length: float):
    """Decode only this window, keeping memory bounded for multi-hour VODs."""
    import numpy as np

    result = subprocess.run([
        ffmpeg_path(), "-nostdin", "-v", "error", "-ss", str(start), "-i", str(source),
        "-t", str(length), "-map", "0:a:0", "-vn", "-ac", "1",
        "-af", "aresample=16000:async=1:first_pts=0", "-ar", "16000", "-f", "s16le", "-",
    ], capture_output=True)
    if result.returncode:
        raise RuntimeError("FFmpeg could not decode the audio. " +
                           result.stderr.decode(errors="replace")[-500:])
    return np.frombuffer(result.stdout, dtype="<i2").astype("float32") / 32768.0


def transcribe(source: Path, *, model: str = "base", language: str | None = None,
               device: str = "cpu", prompt: str = "", log=print) -> list[dict]:
    """Recognize speech locally, returning timestamps in source seconds."""
    from faster_whisper import WhisperModel

    source = Path(source).resolve()
    duration = probe(source)["duration"]
    log(f"Loading Whisper {model} on {device}. First use may download model weights.")
    compute = {"cpu": "int8", "cuda": "float16", "auto": "default"}
    if device not in compute:
        raise ValueError("Choose cpu, cuda or auto for speech recognition.")
    engine = WhisperModel(model, device=device, compute_type=compute[device])
    words = []
    language = None if language in ("", "auto") else language
    for start in range(0, math.ceil(duration), _CHUNK):
        end = min(start + _CHUNK, duration)
        offset = max(start - _OVERLAP, 0)
        audio = _audio(source, offset, min(end + _OVERLAP, duration) - offset)
        if not len(audio):
            continue
        log(f"Transcribing {start:.0f}–{end:.0f} of {duration:.0f} seconds…")
        segments, _ = engine.transcribe(
            audio, language=language, word_timestamps=True, initial_prompt=prompt or None,
            condition_on_previous_text=False, beam_size=3, vad_filter=True,
        )
        for segment in segments:
            for word in segment.words or []:
                text = word.word.strip()
                a = round(max(0.0, float(word.start) + offset), 3)
                b = round(min(duration, float(word.end) + offset), 3)
                # Both windows hear the overlap, but only the one containing
                # a word's midpoint owns it.
                if not text or not a < b or not start <= (a + b) / 2 < end:
                    continue
                if words and a < start and words[-1]["text"] == text and a < words[-1]["end"]:
                    continue
                words.append({"start": a, "end": b, "text": text})
        log(f"Transcribed {100 * end / duration:.0f}% · {len(words)} words.")
    return sorted(words, key=lambda word: word["start"])
