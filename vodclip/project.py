"""Reusable scan and export pipeline. Both interfaces call these functions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .timeline import (find_clips, keywords_from, seconds, validate_clips,
                       write_timestamps, write_transcripts)

DEFAULTS = {
    "source": "", "keywords": "", "output": str(Path.home() / "Videos" / "VOD Clips"),
    "before": 0.25, "after": 0.30, "gap": 0.35, "counter": True,
    "height": 720, "fps": 30, "model": "base", "language": "",
    "device": "cpu", "prompt": "", "font": "",
}
MODELS = ("tiny", "base", "small", "medium", "large-v3", "tiny.en", "base.en", "small.en")


def load_json(path: Path):
    with path.open(encoding="utf-8-sig") as fp:
        return json.load(fp)


def save_json(path: Path, data) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
        temp = Path(f.name)
        try:
            json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    os.replace(temp, path)


def path_from(value: str) -> Path:
    return Path(os.path.expandvars(value.strip().strip('"'))).expanduser().resolve()


def render_options(settings: dict) -> dict:
    options = {k: settings.get(k, DEFAULTS[k]) for k in ("height", "fps", "counter", "font")}
    if type(options["height"]) is not int or type(options["fps"]) is not int:
        raise ValueError("Resolution and frame rate must be integers.")
    if options["height"] not in (720, 1080) or options["fps"] not in (30, 60):
        raise ValueError("Choose 720p or 1080p, and 30 or 60 fps.")
    if not isinstance(options["counter"], bool):
        raise ValueError("The counter option must be true or false.")
    if options["font"]:
        font = path_from(options["font"])
        if not font.is_file():
            raise ValueError("The selected font file does not exist.")
        options["font"] = str(font)
    return options


def settings_from(changes: dict) -> dict:
    if not isinstance(changes, dict):
        raise ValueError("Settings must be a JSON object.")
    unknown = set(changes) - set(DEFAULTS)
    if unknown:
        raise ValueError("Unknown setting(s): " + ", ".join(sorted(unknown)))
    options = {**DEFAULTS, **changes}
    for field in ("source", "output", "language", "prompt", "font"):
        if not isinstance(options[field], str):
            raise ValueError(f"{field} must be a string.")
        options[field] = options[field].strip()
    if not options["output"]:
        options["output"] = DEFAULTS["output"]
    if options["language"] and not re.fullmatch("[a-z]{2,3}", options["language"]):
        raise ValueError("Language should be a lowercase code such as en, or blank.")
    if options["model"] not in MODELS or options["device"] not in ("cpu", "cuda"):
        raise ValueError("Unknown model or device.")
    for key in ("before", "after", "gap"):
        options[key] = seconds(options[key], key, 60)
    if options["keywords"]:
        options["keywords"] = ", ".join(keywords_from(options["keywords"]))
    render_options(options)
    return options


@dataclass
class Project:
    source: Path
    folder: Path
    duration: float
    keywords: list[str]
    clips: list[dict]

    def view(self) -> dict:
        return dict(folder=str(self.folder), duration=self.duration,
                    keywords=self.keywords, clips=self.clips)

    def save(self, folder: Path, clips: list[dict]) -> None:
        try:
            ref = os.path.relpath(self.source, folder)
        except ValueError:  # Windows drive letters can differ.
            ref = str(self.source)
        save_json(folder / "review.json", {
            "version": 1, "source": ref, "keywords": self.keywords, "clips": clips,
        })


def unique_folder(parent: Path, prefix: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path(tempfile.mkdtemp(prefix=f"{prefix}-{stamp}-", dir=parent))


def load_review(path: Path, fps: int) -> Project:
    from .media import probe
    data = load_json(path)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Expected a review.json file created by VOD Keyword Clipper.")
    source = (path.parent / data["source"]).resolve()
    if not source.is_file():
        raise ValueError("The recording moved. Update the source field in review.json.")
    duration = probe(source)["duration"]
    keywords = keywords_from(data["keywords"])
    clips = validate_clips(data["clips"], keywords, duration, fps) if data["clips"] else []
    return Project(source, path.parent, duration, keywords, clips)


def scan(changes: dict, log=print) -> Project:
    from . import media
    cfg = settings_from(changes)
    source = cfg["source"].strip('"')
    if not source:
        raise ValueError("Paste a Twitch VOD URL or choose a video file.")
    if source.lower().endswith(".json") and "://" not in source:
        log("Opening saved edits")
        return load_review(path_from(source), cfg["fps"])
    labels = keywords_from(cfg["keywords"])
    output = path_from(cfg["output"])
    output.mkdir(parents=True, exist_ok=True)
    recording = media.resolve_source(source, output / "sources", height=cfg["height"], log=log)
    recording = recording.resolve()
    duration = media.probe(recording)["duration"]
    stats = recording.stat()
    # Changes to matching, padding or rendering don't require another transcription.
    keys = [1, str(recording), stats.st_size, stats.st_mtime_ns,
            cfg["model"], cfg["language"], cfg["device"], cfg["prompt"]]
    tag = hashlib.sha256(json.dumps(keys).encode()).hexdigest()[:24]
    cache_dir = output / ".vodclip-cache"
    cache_dir.mkdir(exist_ok=True)
    cache = cache_dir / f"{tag}.json"
    if cache.is_file():
        log("Reusing word timestamps from an earlier scan")
        words = load_json(cache)
    else:
        words = media.transcribe(recording, model=cfg["model"], language=cfg["language"] or None,
                                 device=cfg["device"], prompt=cfg["prompt"], log=log)
        if words:
            save_json(cache, words)
    folder = unique_folder(output, "scan")
    write_transcripts(words, folder)
    save_json(folder / "words.json", words)
    clips = find_clips(words, labels, duration, before=cfg["before"], after=cfg["after"], gap=cfg["gap"])
    project = Project(recording, folder, duration, labels, clips)
    project.save(folder, clips)
    log(f"Found {sum(len(c['hits']) for c in clips)} matches in {len(clips)} clips.")
    log(f"Review files saved in {folder}")
    return project


def export(project: Project, clips: list[dict], settings: dict, log=print) -> dict:
    from .render import render
    opts = render_options(settings)
    edits = validate_clips(clips, project.keywords, project.duration, opts["fps"])
    folder = unique_folder(project.folder, "export")
    project.save(folder, edits)
    log(f"Saved a copy of your edits in {folder}")
    video = folder / "montage.mp4"
    render(project.source, video, edits, project.keywords, **opts, log=log)
    info = write_timestamps(folder / "timestamps.csv", edits, project.keywords, opts["fps"])
    save_json(folder / "counts.json", info)
    log(f"Saved {video}")
    return {"video": str(video), **info}
