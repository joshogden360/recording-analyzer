import subprocess
import tempfile
import unittest
from pathlib import Path

from video_analysis import config
from video_analysis.evidence import grab_frame


def mean_gray(image: Path) -> float:
    raw = subprocess.run([config.FFMPEG, "-v", "error", "-i", str(image), "-vf", "scale=8:8", "-f", "rawvideo",
                          "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    return sum(raw) / len(raw)


class GrabFrameTest(unittest.TestCase):
    def test_returns_the_frame_on_screen_not_the_next_one(self):
        # One black frame at 0 s, then one white frame at 3 s, nothing in between: what a player shows
        # at 2 s is the black one.
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "sparse.mp4"
            subprocess.run([config.FFMPEG, "-v", "error", "-y",
                            "-f", "lavfi", "-i", "color=black:s=64x64:r=1:d=1",
                            "-f", "lavfi", "-i", "color=white:s=64x64:r=1:d=1",
                            "-filter_complex", "[0][1]concat=n=2:v=1,setpts='if(eq(N,0),0,3/TB)'[v]", "-map", "[v]",
                            "-fps_mode", "passthrough",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)], check=True)
            before, after = Path(tmp) / "a.jpg", Path(tmp) / "b.jpg"
            self.assertTrue(grab_frame(video, 2.0, before))
            self.assertTrue(grab_frame(video, 3.2, after))
            self.assertLess(mean_gray(before), 60)
            self.assertGreater(mean_gray(after), 200)

    def test_beyond_the_end_gives_the_last_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "short.mp4"
            subprocess.run([config.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=white:s=64x64:r=5:d=1",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)], check=True)
            out = Path(tmp) / "c.jpg"
            self.assertTrue(grab_frame(video, 5.0, out))


if __name__ == "__main__":
    unittest.main()
