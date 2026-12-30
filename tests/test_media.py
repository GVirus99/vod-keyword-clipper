"""Offline input and transcription tests. No Twitch account or model needed."""

import io
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from yt_dlp import YoutubeDL
from yt_dlp.networking import Response

from vodclip import media


PLAYLIST = b"""#EXTM3U
#EXT-X-PLAYLIST-TYPE:EVENT
#EXT-X-TARGETDURATION:1
#EXT-X-MEDIA-SEQUENCE:0
#EXTINF:1.000,
0.ts
"""
INFO = {"protocol": "m3u8_native", "id": "v1234", "is_live": True,
        "url": "https://cdn.invalid/replay.m3u8", "ext": "mp4"}


class InputTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.sources = self.root / "download folder"

    def resolve(self, source, **options):
        return media.resolve_source(source, self.sources, log=lambda _: None, **options)

    def test_existing_file_is_used_in_place(self):
        source = self.root / "a file.mp4"
        source.touch()
        self.assertEqual(self.resolve(str(source)), source)
        self.assertFalse(self.sources.exists())
        with self.assertRaises(FileNotFoundError):
            self.resolve(str(self.root / "absent.mp4"))

    def test_invalid_sources(self):
        for source in ("", "https://www.twitch.tv/videos/invalid", "https://example.com/videos/1",
                       "https://twitch.tv.evil.invalid/a", "https://www.twitch.tv/abc/clip/def",
                       "file:///videos/123", "https://www.twitch.tv@different.invalid/videos/1"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.resolve(source)

    @patch("yt_dlp.YoutubeDL")
    @patch("vodclip.media.probe")
    @patch("vodclip.media._download")
    def test_channel_and_direct_link_share_cached_replay(self, download, probe, client):
        ydl = client.return_value.__enter__.return_value
        ydl.extract_info.side_effect = [{"entries": [{"id": "v1234"}, {"id": "v4567"}]}, INFO, INFO]
        ydl.urlopen.side_effect = lambda _: io.BytesIO(PLAYLIST + b"#EXT-X-ENDLIST\n")
        download.side_effect = lambda ydl, frozen, duration, target, log: target.touch()
        first = self.resolve("https://www.twitch.tv/example/videos?filter=clips")
        second = self.resolve("m.twitch.tv/videos/1234/?t=00h01m")
        third = self.resolve("https://twitch.tv/videos/1234", height=1080)
        self.assertEqual(first, second)
        self.assertNotEqual(first, third)
        self.assertEqual(download.call_count, 2)
        self.assertEqual(ydl.extract_info.call_count, 3)
        probe.assert_called_once_with(first)
        self.assertIn("filter=archives", ydl.extract_info.call_args_list[0].args[0])

    def test_incomplete_encrypted_and_sliding_playlists_fail(self):
        for manifest in (PLAYLIST.replace(b"0.ts", b""),
                         PLAYLIST.replace(b"SEQUENCE:0", b"SEQUENCE:123"),
                         PLAYLIST + b"#EXT-X-KEY:METHOD=AES-128\n"):
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                ydl = Mock()
                ydl.urlopen.return_value = io.BytesIO(manifest)
                media._snapshot(ydl, INFO)

    def test_open_playlist_is_read_once_then_remuxed(self):
        # Generate one real transport-stream segment, then intercept only the
        # network layer. yt-dlp must finish without requesting another playlist.
        raw = self.root / "0.ts"
        subprocess.run([
            media.ffmpeg_path(), "-v", "error",
            "-f", "lavfi", "-i", "color=size=160x90:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=600", "-t", "1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-f", "mpegts", str(raw),
        ], check=True)
        files = {INFO["url"]: PLAYLIST, "https://cdn.invalid/0.ts": raw.read_bytes()}

        def fetch(request):
            url = getattr(request, "url", request)
            content = files.pop(url)
            return Response(io.BytesIO(content), url, {"Content-Length": str(len(content))})

        with patch.object(YoutubeDL, "extract_info", return_value=INFO) as extract, \
                patch.object(YoutubeDL, "urlopen", side_effect=fetch):
            result = self.resolve("https://m.twitch.tv/videos/1234?t=1m")
        extract.assert_called_once_with("https://www.twitch.tv/videos/1234", download=False)
        self.assertFalse(files)
        self.assertEqual(result.name, "twitch-1234-720p-snapshot-1000ms.mp4")
        details = media.probe(result)
        self.assertEqual((details["width"], details["height"]), (160, 90))
        self.assertAlmostEqual(details["fps"], 10, delta=0.01)
        self.assertAlmostEqual(details["duration"], 1, delta=0.1)
        samples = media._audio(result, 0.1, 0.5)
        self.assertEqual(len(samples), 8000)
        self.assertGreater(samples.max(), 0)

    def test_explicit_ffmpeg(self):
        with patch.dict(os.environ, {"FFMPEG_BINARY": str(self.root / "missing")}):
            with self.assertRaisesRegex(RuntimeError, "FFMPEG_BINARY"):
                media.ffmpeg_path()


class TranscriptionTests(unittest.TestCase):
    @patch("vodclip.media._audio", return_value=b"audio")
    @patch("vodclip.media.probe", return_value={"duration": 310.5})
    @patch("faster_whisper.WhisperModel")
    def test_overlap_and_absolute_timestamps(self, model, probe, audio):
        def segment(*entries):
            words = [SimpleNamespace(word=t, start=a, end=b) for t, a, b in entries]
            return [SimpleNamespace(words=words)], None

        model.return_value.transcribe.side_effect = [
            segment((" Hello", 1, 1.3), ("", 2, 3), (" A", 299.4, 299.8), ("B", 299.9, 300.3)),
            segment((" A", 1.4, 1.8), (" B", 1.9, 2.3), ("end.", 12.1, 12.7)),
        ]
        words = media.transcribe(Path("example.mp4"), language="en", prompt="test", log=lambda _: None)
        self.assertEqual(words, [
            {"text": "Hello", "start": 1, "end": 1.3},
            {"text": "A", "start": 299.4, "end": 299.8},
            {"text": "B", "start": 299.9, "end": 300.3},
            {"text": "end.", "start": 310.1, "end": 310.5},
        ])
        self.assertEqual([c.args[1:] for c in audio.call_args_list], [(0, 302), (298, 12.5)])
        model.assert_called_once_with("base", device="cpu", compute_type="int8")
        options = model.return_value.transcribe.call_args.kwargs
        self.assertTrue(options["word_timestamps"])
        self.assertEqual(options["initial_prompt"], "test")


if __name__ == "__main__":
    unittest.main()
