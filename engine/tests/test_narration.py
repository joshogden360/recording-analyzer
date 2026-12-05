import subprocess
import tempfile
import unittest
from pathlib import Path

from video_analysis import config
from video_analysis.pipeline import _link_speech, _without_audio
from video_analysis.probe import probe
from video_analysis.schema import Evidence, Issue, Occurrence, SpeechSegment
from video_analysis.settings import Settings, resolve


def issue(start, end, frame_t=None, quote=None):
    return Issue(title="t", severity="minor", category="ux", confidence="high", start_s=start, end_s=end,
                 occurrences=[Occurrence(start_s=start, end_s=end)],
                 evidence=Evidence(frame_t=frame_t, narration=[quote] if quote else []))


class LinkSpeechTest(unittest.TestCase):
    def setUp(self):
        self.speech = [SpeechSegment(start_s=1, end_s=3, text="I tap save now"),
                       SpeechSegment(start_s=6, end_s=8, text="nothing happened at all"),
                       SpeechSegment(start_s=20, end_s=22, text="now the list")]

    def test_numbers_segments_and_links_by_overlap(self):
        a, b = issue(2, 4), issue(6.2, 7)
        _link_speech([a, b], self.speech)
        self.assertEqual([s.id for s in self.speech], ["SEG-01", "SEG-02", "SEG-03"])
        self.assertEqual(a.speech_refs, ["SEG-01"])
        self.assertEqual(b.speech_refs, ["SEG-02"])

    def test_links_by_quote_and_screenshot_time(self):
        a = issue(10, 11, quote="Nothing happened at all")
        b = issue(15, 16, frame_t=21)
        _link_speech([a, b], self.speech)
        self.assertEqual(a.speech_refs, ["SEG-02"])
        self.assertEqual(b.speech_refs, ["SEG-03"])

    def test_a_whole_recording_issue_only_takes_what_was_said_near_its_screenshot(self):
        a = issue(0, 30, frame_t=7)
        _link_speech([a], self.speech)
        self.assertEqual(a.speech_refs, ["SEG-02"])


class NarrationSettingTest(unittest.TestCase):
    info = {"duration_s": 20.0, "width": 1080, "height": 2400, "size_bytes": 1000}

    def test_defaults_on_and_can_be_switched_off(self):
        self.assertTrue(resolve(Settings(), self.info).narration)
        self.assertFalse(resolve(Settings(narration=False), self.info).narration)

    def test_without_audio_drops_only_the_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.mp4"
            subprocess.run([config.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=white:s=64x64:r=5:d=2",
                            "-f", "lavfi", "-i", "sine=frequency=440:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", str(src)], check=True)
            self.assertTrue(probe(src)["has_audio"])
            out = _without_audio(src, Path(tmp))
            self.assertFalse(probe(out)["has_audio"])
            self.assertEqual(probe(out)["width"], 64)


if __name__ == "__main__":
    unittest.main()


class SpeechTimeTest(unittest.TestCase):
    def test_segments_snap_to_the_sound_they_belong_to(self):
        from video_analysis.speechtime import refine, voiced_intervals
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "talk.mp4"
            # Tone bursts at 1.0-3.3 s, 4.5-7.1 s and 8.5-11.3 s, with a short beep at 0.3 s and one at 12.2 s.
            expr = "+".join(f"between(t,{a},{b})" for a, b in [(0.3, 0.45), (1.0, 3.3), (4.5, 7.1), (8.5, 11.3), (12.2, 12.35)])
            subprocess.run([config.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=white:s=64x64:r=5:d=13",
                            "-f", "lavfi", "-i", f"aevalsrc='0.5*sin(2*PI*300*t)*({expr})':s=16000:d=13",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)], check=True)
            voiced = voiced_intervals(src, 0.0, 13.0, peak_db=-6.0)
            speech = [SpeechSegment(start_s=1.0, end_s=2.0, text="a"), SpeechSegment(start_s=4.0, end_s=6.0, text="b"),
                      SpeechSegment(start_s=8.0, end_s=9.0, text="c")]
            self.assertEqual(refine(speech, voiced), 3)
            for seg, (start, end) in zip(speech, [(1.0, 3.3), (4.5, 7.1), (8.5, 11.3)]):
                self.assertAlmostEqual(seg.start_s, start, delta=0.15)
                self.assertAlmostEqual(seg.end_s, end, delta=0.15)

    def test_segments_with_no_sound_nearby_are_left_alone(self):
        from video_analysis.speechtime import refine
        seg = SpeechSegment(start_s=5.0, end_s=6.0, text="a")
        self.assertEqual(refine([seg], [(0.5, 1.0)]), 0)
        self.assertEqual((seg.start_s, seg.end_s), (5.0, 6.0))
