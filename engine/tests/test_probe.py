import tempfile
import unittest
from pathlib import Path

from tests.fakes import make_streamed_webm, make_video
from video_analysis.probe import ensure_uploadable, probe


class ProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.webm = make_streamed_webm(cls.root / "browser.webm", seconds=8)
        cls.mkv = make_video(cls.root / "screen.mkv", seconds=6, size="1280x720", audio="sine")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def workdir(self, name):
        folder = self.root / name
        folder.mkdir()
        return folder

    def test_streamed_webm_is_measured_and_copied(self):
        info = probe(self.webm)
        self.assertEqual(info["duration_from"], "packets")
        self.assertAlmostEqual(info["duration_s"], 8, delta=0.2)

        work = self.workdir("job-webm")
        copy, mime = ensure_uploadable(self.webm, info, work)
        self.assertEqual((copy.name, mime), ("browser.upload.webm", "video/webm"))
        fixed = probe(copy)
        self.assertEqual(fixed["duration_from"], "header")
        self.assertAlmostEqual(fixed["duration_s"], 8, delta=0.2)

        made = copy.stat().st_mtime_ns
        self.assertEqual(ensure_uploadable(self.webm, info, work), (copy, "video/webm"))   # reused, not redone
        self.assertEqual(copy.stat().st_mtime_ns, made)
        self.assertEqual([p.name for p in work.iterdir()], ["browser.upload.webm"])        # nothing half-written

    def test_other_containers_become_mp4(self):
        info = probe(self.mkv)
        self.assertEqual((info["duration_from"], info["mime_type"]), ("header", ""))
        copy, mime = ensure_uploadable(self.mkv, info, self.workdir("job-mkv"))
        self.assertEqual((copy.name, mime), ("screen.upload.mp4", "video/mp4"))
        self.assertTrue(probe(copy)["has_audio"])

    def test_files_gemini_takes_go_as_they_are(self):
        mp4 = make_video(self.root / "phone.mp4", seconds=3)
        self.assertEqual(ensure_uploadable(mp4, probe(mp4), self.workdir("job-mp4")), (mp4, "video/mp4"))


if __name__ == "__main__":
    unittest.main()
