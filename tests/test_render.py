"""Offline renderer tests. Sources are generated in a temporary directory."""

import subprocess
import tempfile
import unittest
from pathlib import Path

import av

from vodclip.media import ffmpeg_path
from vodclip.render import render


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="clip test ' ")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.source = cls.root / "a recording.mkv"
        subprocess.run([
            str(ffmpeg_path()), "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", "color=black:size=320x180:rate=25:duration=4",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=4",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "pcm_s16le", str(cls.source),
        ], check=True)

    def test_burn_in_and_sync(self):
        target = self.root / "nested folder" / "Montage with counters.mp4"
        clips = [
            {"start": 1, "end": 1.5, "hits": [{"word": "Apple", "time": 1.2}]},
            {"start": 0, "end": 0.2, "hits": []},
            {"start": 3, "end": 4, "hits": [
                {"word": "Pear", "time": 3},
                {"word": "Apple", "time": 3},
                {"word": "Pear", "time": 3.999},
            ]},
        ]
        render(self.source, target, clips, ["Apple", "Pear"], fps=30, height=360, log=lambda _: None)
        data = target.read_bytes()
        self.assertLess(data.index(b"moov"), data.index(b"mdat"))
        with av.open(str(target)) as movie:
            video = movie.streams.video[0]
            audio = movie.streams.audio[0]
            self.assertEqual((video.width, video.height), (640, 360))
            self.assertEqual(video.codec_context.name, "h264")
            self.assertEqual(audio.codec_context.name, "aac")
            self.assertAlmostEqual(float(audio.duration * audio.time_base), 1.7, delta=0.002)
            frames = list(movie.decode(video=0))

        self.assertEqual(len(frames), 51)
        # Check every frame transition, including simultaneous updates, a
        # context-only shot, and a final hit that rounds onto the end boundary.
        masks = []
        for i, frame in enumerate(frames):
            self.assertAlmostEqual(frame.time, i / 30, delta=0.0001)
            image = frame.to_image().convert("L").crop((0, 0, 150, 54))
            self.assertGreater(image.getextrema()[1], 160)
            masks.append(image.tobytes())

        def changed(i):
            return sum(abs(a - b) >= 80 for a, b in zip(masks[i - 1], masks[i]))

        for i in [6, 21, 50]:
            self.assertGreater(changed(i), 5)
        # Motionless labels and no transition on the new context clip.
        for i in [2, 5, 8, 13, 15, 20, 25, 43, 49]:
            self.assertLess(changed(i), 4)

    def test_no_counter_short_clips(self):
        target = self.root / "clean.mp4"
        clips = [
            {"start": i * 0.1, "end": i * 0.1 + 1 / 30, "hits": []}
            for i in range(7)
        ]
        render(self.source, target, clips, ["Pear"], fps=30, height=180, counter=False, log=lambda _: None)
        with av.open(str(target)) as movie:
            audio = movie.streams.audio[0]
            self.assertAlmostEqual(float(audio.duration * audio.time_base), 7 / 30, delta=0.002)
            frames = list(movie.decode(video=0))
        self.assertEqual(len(frames), 7)
        self.assertTrue(all(f.to_image().convert("L").getextrema()[1] < 10 for f in frames))

    def test_safeguards(self):
        clip = {"start": 0, "end": 0.2, "hits": []}
        with self.assertRaises(ValueError):
            render(self.source, self.source, [clip], ["Pear"])
        target = self.root / "existing.mp4"
        target.write_bytes(b"untouched")
        with self.assertRaises(ValueError):
            render(self.source, target, [clip], ["Pear"], font=str(self.root / "absent.ttf"))
        self.assertEqual(target.read_bytes(), b"untouched")


if __name__ == "__main__":
    unittest.main()
