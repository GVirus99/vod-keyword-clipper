"""Exercise the timeline and saved projects offline, without a speech model."""

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vodclip import project
from vodclip.timeline import find_clips, keywords_from, timestamp, validate_clips


def word(text, start, end):
    return {"text": text, "start": start, "end": end}


class TimelineTests(unittest.TestCase):
    def test_settings_and_keyword_normalization(self):
        cfg = project.settings_from({"before": "0.4", "keywords": [" Bell ", "BELL!", "Big  Ben"]})
        self.assertEqual(cfg["before"], 0.4)
        self.assertEqual(keywords_from(cfg["keywords"]), ["Bell", "Big Ben"])
        self.assertEqual(keywords_from("don't, Don’t, Café, CAFÉ"), ["don't", "Café"])
        for bad in ({"typo": 1}, {"fps": 25}, {"counter": "false"}, {"gap": True},
                    {"before": -1}, {"after": "nan"}, {"language": "English"}, {"keywords": "!"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                project.settings_from(bad)

    def test_words_overlapping_phrases_and_silence(self):
        words = [word("LIBERTY,", 0, 0.2), word("Bell!", 0.3, 0.5),
                 word("bellhop", 1, 1.3), word("bell's", 1.4, 1.7),
                 word("Liberty", 2, 2.2), word("BELL", 5, 5.2)]
        clips = find_clips(words, ["Bell", "Liberty Bell"], 5.2, before=0.2, after=0.2, gap=0)
        self.assertEqual([c["hits"] for c in clips], [
            [{"word": "Liberty Bell", "time": 0}, {"word": "Bell", "time": 0.3}],
            [{"word": "Bell", "time": 5}],
        ])
        self.assertEqual((clips[0]["start"], clips[-1]["end"]), (0, 5.2))

    def test_merge_uses_gap_between_padded_clips(self):
        words = [word("Bell", 1, 1.2), word("bell", 1.6, 2), word("bell", 2.41, 3)]
        clips = find_clips(words, ["Bell"], 4, before=0.1, after=0.1, gap=0.2)
        self.assertEqual([len(c["hits"]) for c in clips], [2, 1])
        self.assertAlmostEqual(clips[0]["end"], 2.1)

    def test_reject_invalid_edits(self):
        for clip in ({"start": 0, "end": 0.001}, {"start": 2, "end": 1},
                     {"start": 0, "end": 3}, {"start": 0, "end": float("inf")},
                     {"start": 0, "end": 1, "hits": [{"word": "Bell", "time": 1}]},
                     {"start": 0, "end": 1, "hits": [{"word": "Other", "time": 0}]}):
            with self.subTest(clip=clip), self.assertRaises(ValueError):
                validate_clips([clip], ["Bell"], duration=2, fps=30)

    def test_timestamps_round_across_hours(self):
        self.assertEqual(timestamp(3599.9999), "01:00:00.000")
        self.assertEqual(timestamp(3723.004, srt=True), "01:02:03,004")


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.source = root / "local recording.mp4"
        self.source.touch()
        self.settings = {"source": str(self.source), "output": str(root / "edits"),
                         "keywords": "Liberty, Bell"}
        self.words = [word("Liberty", 1, 1.2), word("Bell!", 1.4, 1.6)]
        probe = patch("vodclip.media.probe", return_value={"duration": 10})
        probe.start()
        self.addCleanup(probe.stop)
        speech = patch("vodclip.media.transcribe", return_value=self.words)
        self.transcribe = speech.start()
        self.addCleanup(speech.stop)

    def scan(self, **changes):
        return project.scan({**self.settings, **changes}, log=lambda _: None)

    def test_cache_reuses_words_but_recomputes_matches(self):
        first = self.scan()
        second = self.scan(keywords="Bell", before=0, counter=False)
        self.transcribe.assert_called_once()
        self.assertNotEqual(first.folder, second.folder)
        self.assertEqual(len(first.clips[0]["hits"]), 2)
        self.assertEqual(second.clips[0]["hits"], [{"word": "Bell", "time": 1.4}])
        self.assertEqual(second.clips[0]["start"], 1.4)
        self.assertEqual(project.load_json(first.folder / "words.json"), self.words)
        self.assertIn("Liberty Bell!", (first.folder / "transcript.txt").read_text("utf-8"))
        self.assertIn("00:00:01,000 --> 00:00:01,600",
                      (first.folder / "transcript.srt").read_text("utf-8"))
        self.scan(prompt="Other names")
        self.source.write_bytes(b"changed recording")
        self.scan(prompt="Other names")
        self.assertEqual(self.transcribe.call_count, 3)

    @patch("vodclip.render.render")
    def test_export_and_reopen_with_setup_and_corrected_hits(self, render):
        scan = self.scan()
        # A setup shot lasts two frames. The final hit rounds past its clip and
        # must appear on the last frame, matching the counter in the video.
        edits = [{"start": 5, "end": 5.06, "text": "Setup"},
                 {"start": 1, "end": 1.5, "hits": [
                     {"word": "Bell", "time": 1.499}, {"word": "Bell", "time": 1}]}]
        info = project.export(scan, edits, {"counter": False, "fps": 30}, log=lambda _: None)
        folder = Path(info["video"]).parent
        self.assertEqual(project.load_json(folder / "counts.json"),
                         {"counts": {"Liberty": 0, "Bell": 2}, "duration": 17 / 30})
        with (folder / "timestamps.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1:], [
            ["2", "Bell", "00:00:01.000", "00:00:00.067", "1"],
            ["2", "Bell", "00:00:01.499", "00:00:00.533", "2"],
        ])
        reopened = self.scan(source=str(folder / "review.json"), keywords="")
        self.transcribe.assert_called_once()
        self.assertEqual(reopened.source, self.source)
        self.assertEqual(reopened.keywords, scan.keywords)
        self.assertEqual(reopened.clips[0]["hits"], [])
        self.assertEqual(reopened.clips, render.call_args.args[2])
        self.assertFalse(render.call_args.kwargs["counter"])
        self.assertEqual(self.scan(source=str(scan.folder / "review.json")).clips, scan.clips)


if __name__ == "__main__":
    unittest.main()
