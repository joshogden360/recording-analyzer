import json
import tempfile
import threading
import unittest
from pathlib import Path

from tests.fakes import FakeLLM, make_streamed_webm, make_video
from video_analysis.errors import Cancelled
from video_analysis.pipeline import analyze
from video_analysis.settings import Settings


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.phone = make_video(root / "phone.mp4", seconds=20, size="390x844", audio="sine")
        cls.quiet = make_video(root / "quiet.mp4", seconds=20, size="1280x720", audio="silent")
        cls.long = make_video(root / "long.mp4", seconds=130, size="320x180", audio=None)
        cls.webm = make_streamed_webm(root / "browser.webm", seconds=20)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def out(self, name):
        return Path(self.tmp.name) / name

    def test_end_to_end(self):
        llm = FakeLLM(refute=("Phantom error toast",))
        stages = []
        result = analyze(self.phone, Settings(), self.out("run1"), llm=llm,
                         on_progress=lambda s, p, m: stages.append(s), job_id="job-1")

        self.assertEqual(result["device"]["type"], "mobile")
        self.assertEqual(result["device"]["observed"], "iPhone 15 simulator")
        self.assertFalse(result["video"]["audio"]["silent"])
        self.assertEqual([i["id"] for i in result["issues"]], ["ISS-01", "ISS-02"])
        save, header = result["issues"]
        self.assertEqual((save["title"], save["severity"], save["category"]), ("Save does nothing", "major", "state"))
        self.assertEqual(header["severity"], "info")             # "cosmetic" mapped onto the scale
        self.assertEqual(header["category"], "layout")
        self.assertEqual(save["region"], {"x": 0.2, "y": 0.1, "w": 0.4, "h": 0.2})
        self.assertEqual(save["verification"]["status"], "confirmed")
        self.assertEqual(save["confidence"], "high")
        self.assertEqual([o["start_s"] for o in save["occurrences"]], [6.0, 12.0])  # re-watch moved 00:02 to 00:06
        self.assertEqual(save["start_s"], 6.0)
        self.assertIn("Saving…", save["evidence"]["on_screen_text"])
        self.assertEqual(save["evidence"]["narration"], ["this should have saved"])
        for issue in result["issues"] + result["dismissed"]:
            self.assertTrue((self.out("run1") / issue["evidence"]["frame"]).is_file(), issue["id"])

        self.assertEqual([i["title"] for i in result["dismissed"]], ["Phantom error toast"])
        self.assertEqual(result["dismissed"][0]["id"], "DIS-01")
        self.assertEqual(result["counts"], {"critical": 0, "major": 1, "minor": 0, "info": 1})
        self.assertEqual(result["flows"][0]["outcome"], "failed")
        self.assertEqual(result["speech"][0]["text"], "this should have saved")
        self.assertEqual(result["usage"]["calls"], 7)            # 1 clip, 1 merge, 3 checks, 2 locates
        self.assertEqual(result["job_id"], "job-1")
        self.assertEqual(stages[0], "probe")
        self.assertEqual(stages[-1], "done")
        for stage in ("upload", "watch", "merge", "verify", "screenshots", "locate"):
            self.assertIn(stage, stages)

        saved = json.loads((self.out("run1") / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["issues"][0]["id"], "ISS-01")
        report = (self.out("run1") / "report.md").read_text(encoding="utf-8")
        self.assertIn("ISS-01 · Save does nothing", report)
        self.assertIn("Dismissed on re-watch", report)
        self.assertIn("evidence/ISS-01.jpg", report)

        again = FakeLLM(refute=("Phantom error toast",))
        rerun = analyze(self.phone, Settings(), self.out("run1"), llm=again)
        self.assertEqual(again.calls, [])                          # every step came from the stored replies
        self.assertEqual(rerun["usage"]["cached_steps"], 7)
        self.assertEqual([i["title"] for i in rerun["issues"]], ["Save does nothing", "Header overlaps the notch"])

    def test_silent_recording(self):
        result = analyze(self.quiet, Settings(verify=False), self.out("quiet"), llm=FakeLLM())
        self.assertTrue(result["video"]["audio"]["silent"])
        self.assertEqual(result["device"]["type"], "desktop")
        self.assertEqual(result["speech"], [])
        self.assertTrue(all(i["evidence"]["narration"] == [] for i in result["issues"]))
        self.assertTrue(any("silent" in w for w in result["warnings"]))
        self.assertEqual({i["verification"]["status"] for i in result["issues"]}, {"skipped"})
        self.assertEqual(len(result["issues"]), 3)                 # nothing re-watched, nothing dismissed

    def test_failed_clip_is_a_warning(self):
        # 130 s at 10 fps needs three clips: 0-43, 38-87, 82-130.
        llm = FakeLLM(fail_clip_starting_at=38)
        result = analyze(self.long, Settings(fps=10, verify=False), self.out("long"), llm=llm)
        self.assertEqual(result["settings"]["clips"], 3)
        self.assertTrue(any("could not be analyzed" in w for w in result["warnings"]))
        self.assertTrue(any("no audio track" in w for w in result["warnings"]))
        self.assertGreater(len(result["timeline"]), 0)

    def test_browser_recording(self):
        # What the app's Browser pane records: a WebM with no duration, no index and no audio track.
        llm = FakeLLM()
        result = analyze(self.webm, Settings(verify=False), self.out("webm"), llm=llm)
        self.assertEqual(llm.uploaded, [("browser.upload.webm", "video/webm")])
        self.assertEqual(result["video"]["name"], "browser.webm")
        self.assertAlmostEqual(result["video"]["duration_s"], 20, delta=0.2)
        self.assertTrue(result["issues"])
        for issue in result["issues"]:
            self.assertTrue((self.out("webm") / issue["evidence"]["frame"]).is_file(), issue["id"])

    def test_range_and_cancel(self):
        result = analyze(self.phone, Settings(start=5, end=15, verify=False), self.out("range"), llm=FakeLLM())
        self.assertEqual(result["video"]["range_s"], [5.0, 15.0])
        for issue in result["issues"]:
            for o in issue["occurrences"]:
                self.assertTrue(5 <= o["start_s"] <= 15)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            analyze(self.phone, Settings(), self.out("canceled"), llm=FakeLLM(), cancel=cancel)


if __name__ == "__main__":
    unittest.main()
