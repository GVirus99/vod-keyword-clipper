# VOD Keyword Clipper

Make a highlight video every time someone says a word or phrase in a Twitch replay or a local recording. Preview the cuts and fix the counts in a browser on your computer. Export an MP4 with simple white counters or a clean picture.

## Start here

1. Install **64-bit [Python 3.12 or 3.11](https://www.python.org/downloads/)** on a computer. On Windows, enable the Python launcher or add Python to PATH.
2. Extract the **whole ZIP** to a writable folder. Keep the files together.
3. Launch the app using the instructions below. Leave the terminal window open while you work. The first run installs dependencies into a private `.venv` folder.
4. In the browser, paste a public Twitch video URL, a channel URL for its latest available replay, or choose a local video. Enter terms such as `Liberty, Bell` and pick an output folder.
5. Click **Scan video**. The first scan downloads a speech model. A long stream can take a while.
6. **Preview** the cuts, correct the matches and click **Export MP4**. Choose **Open output folder** to find `montage.mp4`.

| Computer | Launch |
| --- | --- |
| Windows | Double-click **Start Windows.bat**, or open a terminal in the extracted folder and run `py start.py`. |
| macOS | Double-click **Start Mac.command**. If macOS blocks the downloaded launcher, open Terminal in the extracted folder and run `python3.12 start.py` or `python3.11 start.py`. |
| Linux | In the extracted folder run `python3 start.py` with Python 3.11 or newer and the matching `venv` package installed. |

If the browser doesn't open, use the local address printed in the terminal. To stop the app, wait for any export to finish and press **Ctrl+C** in that window. The app runs on the computer. You can save the ZIP on a phone, forward it, or transfer the exported H.264/AAC video to a phone.

## Review and correct the edit

- **Check who spoke.** Whisper listens to the whole first audio track, including game dialogue and guests. It can miss fast repetitions, substitute similar words, or invent words in noise. The tallies measure the checked matches.
- **Change a cut.** Start and end are seconds from the beginning of the source. Context in the excerpt can include words outside the cut. Uncheck a clip to drop it. Uncheck a word to remove only its count. To remove a word from the recording too, trim the cut or exclude the clip.
- **Add a missed word.** Use **+ Add word** inside an existing clip. For a separate moment, use **+ Add clip**, enter the boundaries, choose the word and set its time. Overlapping manual clips play the shared footage twice.
- **Include the setup.** Use **+ Add clip**, choose *Beginning* and leave the word at *None (context only)*. You can also extend the first cut. You decide which explanation to include.
- **Reopen work.** Each scan saves an initial `review.json`. Each export saves its own updated `review.json` before encoding. Open either one as the source to skip downloading and transcription. The saved review provides the keywords. Edits in a browser tab are temporary until you export.
- **Preview tips.** H.264 MP4 with AAC audio works best. Some browsers cannot preview MKV or other codecs that FFmpeg can still export. Use a local player to check those sources.

The counters change instantly at the start of each retained hit. They use regular white Arial when available, with a thin dark outline for legibility. A fallback font is used on systems without Arial. To cover other writing systems, choose a suitable TTF or OTF file in **Counter font**.

## Reuse your settings

No code changes are needed. Copy `settings.example.json` to `settings.json` in the app folder to supply your own defaults. Keep `settings.json` private. The launchers read it when starting from that folder. You can also specify a different file with `--config`. Command-line values override the file.

| Setting | What it does |
| --- | --- |
| `source` | Public Twitch VOD or channel URL, video path, or a saved review file. |
| `keywords` | Up to 12 words or phrases as a JSON list or a comma-separated string. A comma separates terms. Each can be up to 64 characters. |
| `output` | Folder for new downloads, scans and their exports. Defaults to `~/Videos/VOD Clips` on the current computer. Reopening a review puts subsequent exports beside that review. |
| `before`, `after` | Seconds of extra footage before and after each match. Defaults are 0.25 and 0.30. |
| `gap` | Merge nearby cuts when the gap after padding is at most this many seconds. Defaults to 0.35. Counts stay separate. |
| `height`, `fps` | 720 or 1080 pixels high at 30 or 60 fps. The initial height also guides Twitch download quality. Raising it after scanning cannot restore detail from a lower-resolution source. |
| `model` | `tiny`, `base` (default), `small`, `medium`, `large-v3` or `tiny.en`, `base.en`, `small.en` for English. Try `small.en` for English speech if the base model misses terms. |
| `language`, `prompt` | Leave language blank for detection or enter a code like `en`. Optionally hint at names or vocabulary with a short prompt. |
| `device` | `cpu` works without a graphics card. `cuda` requires a compatible NVIDIA GPU and CUDA libraries. |
| `counter`, `font` | Boolean `true` or `false` to show or hide the counts. Leave the font blank to select automatically. |

Paths can start with `~` for the current user's home folder. Relative paths use the terminal's working directory. In JSON on Windows, use forward slashes or double each backslash.

Matching ignores capitalization and surrounding punctuation. `Bell` matches `bell!` and `bell-shaped`, while `bellhop` and `bell's` are different words. `Liberty Bell` matches the phrase. If you include both `Bell` and `Liberty Bell`, the same utterance can increment both. A pause over 1.5 seconds between words breaks a phrase. Matching works best for languages with spaces between words.

## Run from a terminal

Run these in the extracted folder. Replace `python` with your Python command. The URL and filenames below are examples.

```sh
# Open the local app
python start.py

# Scan a public replay and export the automatically selected clips
python start.py --source "https://www.twitch.tv/videos/1234567890" --keywords "Liberty,Bell" --output "./videos"

# Create a transcript and initial review without rendering
python start.py --source "game night.mp4" --keywords "good game,let's go" --scan-only

# Re-export a saved edit without counters
python start.py --source "path/to/review.json" --height 1080 --fps 60 --no-counter

# Run a settings file containing a source, or open it in the browser
python start.py --config settings.json
python start.py --ui --config settings.json
python start.py --help
```

A CLI run with a source exports automatically unless you use `--scan-only` or `--ui`. With no matches, the scan files are still saved. The app can open the empty review to add clips by hand.

## What gets saved

- `sources/` holds downloaded replays. Local input videos are read in place. A channel URL can resolve to a different video next time. Use a direct VOD link for repeatable results. A growing replay captures the segment list available at scan time, when Twitch makes it available.
- `.vodclip-cache/` stores word timestamps. Changing only the keywords or cut lengths reuses the transcription in the same output folder. A new model, language, prompt, device or changed file triggers a new transcription.
- Each `scan-.../` holds `transcript.txt`, `transcript.srt` for the source, `words.json` and `review.json`.
- Each `export-.../` holds `montage.mp4`, `timestamps.csv` with original and montage times, `counts.json` and the exported `review.json`. The clip list gives playback order. A clip with no hits contributes footage only. If you move the original video, update the review's `source` relative to the review file, or use its new full path.

Use recordings you have permission to download and edit. The app works with accessible public Twitch archives and local files. It does not ask for credentials or handle restricted replays. Downloads can temporarily require about twice the size of a recording, plus space for the model and exports.

The interface listens on `127.0.0.1`. Speech recognition and video editing run locally. Internet access is needed for package installation, model downloads and retrieving Twitch media. No paid transcription service or API key is required. Share the original ZIP or clean source tree. Keep personal settings, downloads, caches, transcripts and reviews out of a public repository.

## Troubleshooting and development

- If **Browse** is unavailable, type or paste the path. On Linux the file picker uses Tkinter.
- If setup fails, check Python's version and internet access. Try a new extraction in a writable folder using Python 3.11 or 3.12. Virtual environments are machine-specific.
- If Twitch changes its download interface, update yt-dlp with `.venv/bin/python -m pip install -U yt-dlp` (Windows `.venv\Scripts\python.exe -m pip install -U yt-dlp`). If the replay is no longer available, select a saved recording.
- FFmpeg is selected from `FFMPEG_BINARY`, then PATH, then the imageio-ffmpeg package. An explicitly configured binary must exist and support libx264 and AAC. A separate ffprobe install is unnecessary.
- For a manual install, activate your preferred virtual environment, run `python -m pip install -r requirements.txt` and launch `python -m vodclip`. Run the offline tests with `python -m unittest discover -s tests -v`. They create short test videos and simulate Twitch playlists without downloading a speech model.
- Core Python modules are `media.py` for input and speech, `timeline.py` for matching and counts, `project.py` for saved state, `render.py` for FFmpeg encoding, and `server.py` for the browser interface. HTML, CSS and JavaScript live under `vodclip/web`.
