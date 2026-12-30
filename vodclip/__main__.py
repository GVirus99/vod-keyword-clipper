"""Launch the local browser app or run a job from the command line."""

import argparse
from pathlib import Path
import sys

from .project import DEFAULTS, MODELS, export, load_json, scan, settings_from


def main():
    parser = argparse.ArgumentParser(prog="vodclip", description=__doc__)
    parser.add_argument("--config", type=Path, help="JSON defaults (otherwise settings.json if present)")
    parser.add_argument("--ui", action="store_true", help="open the browser with the supplied defaults")
    parser.add_argument("--no-browser", action="store_true", help="print the app address without opening it")
    parser.add_argument("--port", type=int, default=0, help="local app port (default: automatic)")
    parser.add_argument("--scan-only", action="store_true", help="save the transcript and edits without encoding")
    parser.add_argument("--source", help="Twitch VOD or channel URL, local video, or saved review.json")
    parser.add_argument("--keywords", help="comma-separated words or phrases")
    parser.add_argument("--output", help="folder for new scans and downloads")
    for name, purpose in (("before", "lead-in"), ("after", "tail"), ("gap", "merge distance")):
        parser.add_argument("--" + name, type=float, help=f"{purpose} in seconds (default {DEFAULTS[name]})")
    parser.add_argument("--counter", action=argparse.BooleanOptionalAction, help="display running word counts")
    parser.add_argument("--model", choices=MODELS)
    parser.add_argument("--language", help="speech language code, e.g. en (default: detect)")
    parser.add_argument("--device", choices=("cpu", "cuda"))
    parser.add_argument("--prompt", help="optional vocabulary hint for speech recognition")
    parser.add_argument("--font", help="optional path to a TTF or OTF counter font")
    parser.add_argument("--height", type=int, choices=(720, 1080))
    parser.add_argument("--fps", type=int, choices=(30, 60))
    args = parser.parse_args()

    config = args.config or Path("settings.json")
    raw = load_json(config.expanduser()) if args.config or config.is_file() else {}
    if not isinstance(raw, dict):
        parser.error("Settings must be a JSON object.")
    raw.update({k: v for k, v in vars(args).items() if k in DEFAULTS and v is not None})
    settings = settings_from(raw)
    if args.ui or (not args.scan_only and args.source is None and
                   (args.config is None or not settings["source"])):
        from .server import serve
        serve(settings, args.port, not args.no_browser)
        return

    project = scan(settings)
    print(f"Review: {project.folder / 'review.json'}")
    if args.scan_only:
        return
    if not project.clips:
        print("No matching clips. Try other keywords or open the review in the app to add clips.")
        return
    result = export(project, project.clips, settings)
    print(" · ".join(f"{key}: {n}" for key, n in result["counts"].items()))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        sys.exit(f"VOD Keyword Clipper: {exc}")
