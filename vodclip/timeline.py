"""Word matching, review checks and shared source/montage time calculations."""

from __future__ import annotations

import csv
import math
import re
import unicodedata
from bisect import bisect_left, bisect_right
from pathlib import Path


def tokens(text: str) -> list[str]:
    """Treat hyphens as boundaries, keep contractions together."""
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*", text)


def keywords_from(value: str | list[str]) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        raise ValueError("Enter words or phrases separated by commas.")
    seen = set()
    result = []
    for item in value:
        if not isinstance(item, str) or len(item.strip()) > 64:
            raise ValueError("Each keyword or phrase can be up to 64 characters.")
        if "," in item:
            raise ValueError("Use a separate list item for each keyword. Commas separate terms.")
        term = " ".join(item.split())
        key = tuple(tokens(term))
        if not term or key in seen:
            continue
        if not key:
            raise ValueError("Keywords must include letters or digits.")
        result.append(term)
        seen.add(key)
    if not 1 <= len(result) <= 12:
        raise ValueError("Enter between 1 and 12 different words or phrases.")
    return result


def seconds(value, label: str, maximum: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        result = math.nan
    if isinstance(value, bool) or not 0 <= result <= maximum or not math.isfinite(result):
        raise ValueError(f"{label} must be between 0 and {maximum:g} seconds.")
    return result


def timestamp(value: float, srt: bool = False) -> str:
    secs, ms = divmod(round(value * 1000), 1000)
    hrs, secs = divmod(secs, 3600)
    mins, secs = divmod(secs, 60)
    return f"{hrs:02}:{mins:02}:{secs:02}{',' if srt else '.'}{ms:03}"


def words_text(words: list[dict]) -> str:
    s = " ".join(w["text"].strip() for w in words)
    return re.sub(r"\s+([,.;!?…:])", r"\1", s).strip()


def write_transcripts(words: list[dict], folder: Path) -> None:
    """Emit short, readable subtitle groups while retaining word data separately."""
    groups = []
    group = []
    for w in words:
        if group and (w["start"] - group[-1]["end"] > 1.0
                      or w["end"] - group[0]["start"] > 6
                      or len(words_text(group)) >= 74):
            groups.append(group)
            group = []
        group.append(w)
        if w["text"].rstrip().endswith((".", "!", "?", "。", "！", "？")):
            groups.append(group)
            group = []
    if group:
        groups.append(group)
    with (folder / "transcript.txt").open("w", encoding="utf-8") as txt, \
            (folder / "transcript.srt").open("w", encoding="utf-8") as srt:
        for i, row in enumerate(groups, 1):
            a, b = row[0]["start"], max(row[-1]["end"], row[0]["start"] + 0.001)
            caption = words_text(row)
            print(f"[{timestamp(a)}] {caption}", file=txt)
            print(f"{i}\n{timestamp(a, True)} --> {timestamp(b, True)}\n{caption}\n", file=srt)


def find_clips(words: list[dict], keywords: list[str], duration: float, *,
               before: float, after: float, gap: float) -> list[dict]:
    """Match every whole-token occurrence. Overlapping phrases count separately."""
    patterns = [(term, tokens(term)) for term in keywords]
    stream = [(token, i) for i, w in enumerate(words) for token in tokens(w["text"])]
    clips = []
    for j, (first, index) in enumerate(stream):
        for label, phrase in patterns:
            if first != phrase[0] or j + len(phrase) > len(stream):
                continue
            sample = stream[j:j + len(phrase)]
            if [token for token, _ in sample] != phrase:
                continue
            # A keyword phrase cannot span a long silence.
            if any(words[b]["start"] - words[a]["end"] > 1.5
                   for (_, a), (_, b) in zip(sample, sample[1:])):
                continue
            t = words[index]["start"]
            if not 0 <= t < duration:
                continue
            stop = max(words[sample[-1][1]]["end"], t + 0.05)
            a, b = max(t - before, 0.0), min(stop + after, duration)
            # Avoid displaying artifacts such as 52.300000000000004 in an editor.
            a, b = round(a, 6), min(round(b, 6), duration)
            hit = {"word": label, "time": t}
            if clips and a <= clips[-1]["end"] + gap + 1e-8:
                clips[-1]["end"] = max(clips[-1]["end"], b)
                clips[-1]["hits"].append(hit)
            else:
                clips.append({"start": a, "end": b, "hits": [hit]})
    starts = [w["start"] for w in words]
    for clip in clips:
        lo = max(0, bisect_left(starts, clip["start"]) - 4)
        hi = bisect_right(starts, clip["end"]) + 4
        clip["text"] = words_text(words[lo:hi])
    return clips


def validate_clips(clips: list[dict], keywords: list[str], duration: float,
                   fps: int) -> list[dict]:
    """Preserve review order. Empty hits are intentional context-only shots."""
    if not isinstance(clips, list) or not clips:
        raise ValueError("Select at least one clip before exporting.")
    clean = []
    for i, clip in enumerate(clips, 1):
        if not isinstance(clip, dict) or not isinstance(clip.get("hits", []), list):
            raise ValueError(f"Invalid review entry at clip {i}.")
        start = seconds(clip.get("start"), f"Start of clip {i}", duration)
        end = seconds(clip.get("end"), f"End of clip {i}", duration)
        if round((end - start) * fps) < 1:
            raise ValueError(f"Clip {i} is too short. Its end must come after its start.")
        hits = []
        for hit in clip.get("hits", []):
            if not isinstance(hit, dict) or hit.get("word") not in keywords:
                raise ValueError(f"Clip {i} contains an unknown keyword.")
            t = seconds(hit.get("time"), f"Word time in clip {i}", duration)
            if not start <= t < end:
                raise ValueError(f"Clip {i} omits {hit['word']} at {t:.3f}s. "
                                 "Adjust its boundaries or remove the hit.")
            hits.append({"word": hit["word"], "time": t})
        clean.append({"start": start, "end": end, "hits": sorted(hits, key=lambda h: h["time"]),
                      "text": str(clip.get("text", ""))})
    return clean


def safe_cell(value: str) -> str:
    return "'" + value if value.startswith(("=", "-", "+", "@")) else value


def write_timestamps(path: Path, clips: list[dict], keywords: list[str], fps: int):
    """Keep CSV times aligned to the actual output frames, even across many cuts."""
    cursor = 0
    counts = dict.fromkeys(keywords, 0)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["Clip", "Keyword", "Source time", "Montage time", "Count for keyword"])
        for index, clip in enumerate(clips, 1):
            frames = round((clip["end"] - clip["start"]) * fps)
            for hit in clip["hits"]:
                label, time = hit["word"], hit["time"]
                local = min(frames - 1, max(0, round((time - clip["start"]) * fps)))
                counts[label] += 1
                writer.writerow([index, safe_cell(label), timestamp(time),
                                 timestamp((cursor + local) / fps), counts[label]])
            cursor += frames
    return {"counts": counts, "duration": cursor / fps}
