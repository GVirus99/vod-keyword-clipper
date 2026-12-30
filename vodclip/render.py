"""Seek to each clip, burn optional counters, and assemble a portable MP4."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import av
from PIL import Image, ImageDraw, ImageFont

from .media import ffmpeg_path

_SAMPLE_RATE = 48_000


def _load_font(path: str | None, size: int):
    if path:
        try:
            return ImageFont.truetype(str(Path(path).expanduser()), size)
        except OSError as exc:
            raise ValueError(f"Cannot load the counter font {path!r}. Choose a TTF or OTF file.") from exc

    # Pillow searches the platform's font directories. No font file is bundled.
    for name in ("Arial.ttf", "LiberationSans-Regular.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


class _Overlay:
    """Draw a new fixed-position text layer only when a number changes."""

    def __init__(self, keywords, totals, width, height, font):
        self.keywords = keywords
        self.counts = Counter()
        # Reserve space for the full count so digits never resize as counts rise.
        size = max(10, round(height * 42 / 1080))
        self.font = _load_font(font, size)
        labels = [f"{key}: {'8' * len(str(totals[key]))}" for key in keywords]
        widest = max(self.font.getlength(label) for label in labels)
        max_width = width * 0.88
        max_height = height * 0.88
        fit = min(1, max_width / widest, max_height / (size * 1.23 * len(labels)))
        if fit < 1:
            size = int(fit * size)
            if size < 8:
                raise ValueError("The counter does not fit. Use fewer or shorter keywords or disable it.")
            self.font = _load_font(font, size)
        self.stroke = max(1, round(size / 32))
        self.advance = round(size * 1.18)
        self.margin = (round(height / 27), round(height / 36))
        self.size = (
            int(max(self.font.getlength(label) for label in labels)) + 4 * self.stroke + 4,
            self.advance * len(labels) + 4 * self.stroke,
        )
        self.pixels = self._draw()

    def _draw(self):
        image = Image.new("RGBA", self.size)
        draw = ImageDraw.Draw(image)
        for line, key in enumerate(self.keywords):
            draw.text(
                (2 * self.stroke, 2 * self.stroke + line * self.advance),
                f"{key}: {self.counts[key]}",
                font=self.font,
                anchor="lt",
                fill="white",
                stroke_fill=(0, 0, 0, 200),
                stroke_width=self.stroke,
            )
        return image.tobytes()

    def frames(self, clip, fps, length):
        changes = defaultdict(list)
        for hit in clip["hits"]:
            frame = round((hit["time"] - clip["start"]) * fps)
            changes[max(0, min(frame, length - 1))].append(hit["word"])
        for index in range(length):
            if index in changes:
                self.counts.update(changes[index])
                self.pixels = self._draw()
            yield self.pixels


def _run(command, frames=None):
    """Use a normal stdin pipe even on Windows. Never buffer a clip in RAM."""
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL if frames is None else subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=errors,
        ) as process:
            if frames is not None:
                try:
                    with process.stdin as pipe:
                        for data in frames:
                            pipe.write(data)
                except BrokenPipeError:
                    # The underlying error will be in FFmpeg's diagnostic output.
                    pass
            status = process.wait()
        if status:
            errors.seek(0)
            detail = errors.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"FFmpeg failed ({status}). {detail[-1800:]}")


def render(
    source: Path,
    target: Path,
    clips: list[dict],
    keywords: list[str],
    *,
    fps: int = 30,
    height: int = 720,
    counter: bool = True,
    font: str | None = None,
    log=print,
) -> None:
    """Render ordered clips with absolute source times and optional word hits.

    Intermediate MOV files use intrafile H.264 and uncompressed PCM. Only the
    joined audio is encoded to AAC, avoiding encoder delay at every edit.
    """
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target:
        raise ValueError("Choose a montage file different from the source.")
    if not clips or (counter and not keywords):
        raise ValueError("Select clips and at least one keyword before rendering.")
    if not 1 <= fps <= 120 or height < 2 or height % 2:
        raise ValueError("Use 1 to 120 frames per second and an even output height.")
    with av.open(str(source)) as container:
        if not container.streams.video or not container.streams.audio:
            raise ValueError("The recording must include both a video and an audio track.")
        video = container.streams.video[0]
        width = max(2, 2 * round(height * video.width / (2 * video.height)))

    totals = Counter(hit["word"] for clip in clips for hit in clip["hits"])
    if totals.keys() - set(keywords):
        raise ValueError("One or more hits have a label missing from the keywords.")
    overlay = _Overlay(keywords, totals, width, height, font) if counter else None
    base = [str(ffmpeg_path()), "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vodclip-", dir=target.parent) as directory:
        work = Path(directory)
        manifest = work / "cuts.ffconcat"
        lines = ["ffconcat version 1.0"]
        frame_count = 0
        for i, clip in enumerate(clips):
            start = clip["start"]
            n = round((clip["end"] - start) * fps)
            if start < 0 or n < 1:
                raise ValueError(f"Clip {i + 1} has an invalid time range.")
            log(f"Rendering clip {i + 1} of {len(clips)}")
            # A little preroll keeps a frame available at a cut near the end of
            # a low-frame-rate input. Seek before -i to skip unneeded hours.
            lead = min(fps // 4, int(start * fps))
            seek = max(0, start - lead / fps)
            audio_lead = round(lead * _SAMPLE_RATE / fps)
            samples = round((frame_count + n) * _SAMPLE_RATE / fps) - round(
                frame_count * _SAMPLE_RATE / fps
            )
            fade = min(samples // 4, 384)  # Up to 8 ms to soften clicks.
            video_filter = (
                f"[0:v:0]fps={fps}:start_time=0,tpad=stop_mode=clone:stop={n},"
                f"trim=start_frame={lead}:end_frame={lead + n},setpts=PTS-STARTPTS,"
                f"scale=-2:{height},setsar=1,format=yuv420p"
            )
            audio_filter = (
                f"[0:a:0]aresample={_SAMPLE_RATE}:async=1:first_pts=0,"
                f"apad=whole_len={audio_lead + samples},"
                f"atrim=start_sample={audio_lead}:end_sample={audio_lead + samples},"
                f"asetpts=N/SR/TB,afade=t=in:ns={fade},"
                f"afade=t=out:ss={samples - fade}:ns={fade}[a]"
            )
            name = f"clip-{i:06d}.mov"
            command = [
                *base, "-ss", f"{seek:.9f}", "-t", f"{(lead + n) / fps + 0.2:.9f}",
                "-i", str(source),
            ]
            frames = None
            if overlay is not None:
                w, h = overlay.size
                x, y = overlay.margin
                command += [
                    "-f", "rawvideo", "-pixel_format", "rgba", "-video_size", f"{w}x{h}",
                    "-framerate", str(fps), "-i", "pipe:0",
                ]
                video_filter += f"[base];[base][1:v]overlay={x}:{y}:shortest=1"
                frames = overlay.frames(clip, fps, n)
            command += [
                "-filter_complex", f"{video_filter}[v];{audio_filter}",
                "-map", "[v]", "-map", "[a]", "-map_metadata", "-1",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                "-pix_fmt", "yuv420p", "-bf", "0", "-c:a", "pcm_s16le",
                "-ac", "2", "-ar", str(_SAMPLE_RATE), str(work / name),
            ]
            _run(command, frames)
            # Round the cumulative timeline, not each individual clip.
            micros = round((frame_count + n) * 1e6 / fps) - round(frame_count * 1e6 / fps)
            lines.extend((f"file {name}", f"duration {micros / 1e6:.6f}"))
            frame_count += n

        log("Joining clips and encoding audio")
        manifest.write_text("\n".join(lines) + "\n", encoding="ascii")
        movie = work / "montage.mp4"
        _run([
            *base, "-f", "concat", "-i", str(manifest),
            "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
            "-af", "asetpts=N/SR/TB", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", str(movie),
        ])
        with av.open(str(movie)) as result:
            if not result.streams.audio or not result.streams.video:
                raise RuntimeError("The rendered montage is missing audio or video.")
            if result.streams.video[0].frames != frame_count:
                raise RuntimeError("Some frames are missing. Check the source and clip boundaries.")
        os.replace(movie, target)
