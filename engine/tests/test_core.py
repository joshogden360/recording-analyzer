import json
import os
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from video_analysis.jobs import allowed_roots
from video_analysis.pipeline import _region
from video_analysis.plan import OVERLAP_S, clip_plan, estimate
from video_analysis.probe import guess_device
from video_analysis.schema import ChunkLog, Synthesis, gemini_schema, lenient
from video_analysis.server import origin_allowed
from video_analysis.settings import Settings, resolve
from video_analysis.timecode import fmt, to_seconds


def info(duration=60.0, width=1170, height=2532, size=50_000_000):
    return {"duration_s": duration, "width": width, "height": height, "size_bytes": size, "has_audio": True}


class TimecodeTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(to_seconds("12:03"), 723)
        self.assertEqual(to_seconds("1:02:03"), 3723)
        self.assertEqual(to_seconds("75:30"), 4530)
        self.assertEqual(to_seconds("42.5s"), 42.5)
        self.assertEqual(to_seconds(7), 7.0)
        for bad in ("", None, "soon", "-3", True):
            self.assertIsNone(to_seconds(bad))

    def test_format(self):
        self.assertEqual(fmt(723.9), "12:03")
        self.assertEqual(fmt(3723), "1:02:03")
        self.assertEqual(fmt(5, hours=True), "0:00:05")
        self.assertEqual(fmt(None), "")


class PlanTest(unittest.TestCase):
    def test_long_recording_splits_into_overlapping_clips(self):
        clips = clip_plan(0, 2160, fps=1)
        self.assertEqual(len(clips), 6)
        self.assertEqual(clips[0], (0.0, 360.0))
        self.assertEqual(clips[1], (360.0 - OVERLAP_S, 720.0))
        self.assertEqual(clips[-1][1], 2160.0)
        for (s1, e1), (s2, _) in zip(clips, clips[1:]):
            self.assertEqual(s2 + OVERLAP_S, e1)   # each clip starts OVERLAP_S before the last ended

    def test_more_frames_means_shorter_clips(self):
        self.assertGreater(len(clip_plan(0, 2160, fps=2)), len(clip_plan(0, 2160, fps=1)))

    def test_short_and_offset_ranges(self):
        self.assertEqual(clip_plan(0, 45.4, fps=2), [(0.0, 46.0)])
        self.assertEqual(clip_plan(600.2, 700.9, fps=1), [(600.0, 701.0)])

    def test_estimate(self):
        r = resolve(Settings(depth="balanced"), info(duration=2160, width=1914, height=1040, size=327_000_000))
        e = estimate(r, 327_000_000)
        self.assertEqual(e["clips"], 6)
        self.assertGreater(e["cost_usd"], 0.5)
        r.model = r.verify_model = "some-unpriced-model"
        self.assertIsNone(estimate(r, 327_000_000)["cost_usd"])


class DeviceAndSettingsTest(unittest.TestCase):
    def test_guess_device(self):
        self.assertEqual(guess_device(1170, 2532)["type"], "mobile")
        self.assertEqual(guess_device(1640, 2360)["type"], "tablet")
        self.assertEqual(guess_device(2048, 1536)["type"], "tablet")
        self.assertEqual(guess_device(1914, 1040)["type"], "desktop")
        self.assertEqual(guess_device(0, 0)["type"], "desktop")

    def test_resolve_defaults(self):
        short = resolve(Settings(), info(duration=120))
        self.assertEqual((short.device, short.device_source, short.fps, short.verify), ("mobile", "auto", 2, True))
        long = resolve(Settings(device="desktop"), info(duration=2000))
        self.assertEqual((long.device, long.device_source, long.fps), ("desktop", "user", 1))
        quick = resolve(Settings(depth="fast"), info())
        self.assertFalse(quick.verify)
        custom = resolve(Settings(model="gemini-4-neon", verify=False), info())
        self.assertEqual((custom.model, custom.verify_model, custom.verify), ("gemini-4-neon", "gemini-4-neon", False))

    def test_ranges(self):
        r = resolve(Settings(start="00:10", end="1:00"), info(duration=120))
        self.assertEqual((r.start_s, r.end_s), (10, 60))
        r = resolve(Settings(end=500), info(duration=120))
        self.assertEqual(r.end_s, 120)
        with self.assertRaises(ValueError):
            resolve(Settings(start=119.5), info(duration=120))

    def test_bad_settings(self):
        for bad in ({"start": "60", "end": "30"}, {"depth": "ultra"}, {"surprise": 1}, {"start": "later"},
                    {"fps": 0}, {"model": "../etc"}):
            with self.assertRaises(ValidationError, msg=bad):
                Settings(**bad)
        self.assertEqual(len(Settings(focus=[]).focus), 8)


class SchemaTest(unittest.TestCase):
    def test_gemini_schema_is_flat_and_fully_required(self):
        for model in (ChunkLog, Synthesis):
            schema = gemini_schema(model)
            text = json.dumps(schema)
            self.assertNotIn("$ref", text)
            self.assertNotRegex(text, r'"title": "')      # schema titles, not the property named title
            self.assertNotIn('"default"', text)
        obs = gemini_schema(ChunkLog)["properties"]["observations"]["items"]
        self.assertEqual(set(obs["required"]), set(obs["properties"]))

    def test_lenient_keeps_the_good_parts(self):
        log = lenient(ChunkLog, {"events": [{"t": "00:01", "kind": "click", "text": "ok"}, "junk"],
                                 "observations": [{"title": "a", "severity": "blocker", "category": "layout"}],
                                 "speech": "not a list"})
        self.assertEqual([e.kind for e in log.events], ["action"])
        self.assertEqual((log.observations[0].severity, log.observations[0].category), ("critical", "layout"))
        self.assertEqual(log.speech, [])


class RegionTest(unittest.TestCase):
    def test_box_becomes_fractions(self):
        r = _region({"visible": True, "box_2d": [100, 200, 300, 600]})
        self.assertEqual((r.x, r.y, r.w, r.h), (0.2, 0.1, 0.4, 0.2))

    def test_out_of_range_values_are_clamped(self):
        r = _region({"visible": True, "box_2d": [-50, 900, 400, 1200]})
        self.assertEqual((r.x, r.y, r.w, r.h), (0.9, 0.0, 0.1, 0.4))

    def test_no_region_when_unhelpful(self):
        for found in ({"visible": False, "box_2d": [100, 200, 300, 600]},   # not in this frame
                      {"visible": True, "box_2d": []},
                      {"visible": True, "box_2d": [100, 200, 300]},
                      {"visible": True, "box_2d": [300, 200, 100, 600]},       # upside down
                      {"visible": True, "box_2d": [0, 0, 1000, 1000]},         # the whole screen
                      {}):
            self.assertIsNone(_region(found), found)


class OriginTest(unittest.TestCase):
    def test_patterns(self):
        old = os.environ.get("VA_CORS_ORIGINS")
        os.environ["VA_CORS_ORIGINS"] = "http://localhost:3000,https://*.vusercontent.net"
        try:
            self.assertTrue(origin_allowed("http://localhost:3000"))
            self.assertTrue(origin_allowed("https://abc-123.vusercontent.net"))
            self.assertFalse(origin_allowed("https://evil.com"))
            self.assertFalse(origin_allowed("https://a.b.vusercontent.net"))
            self.assertFalse(origin_allowed("https://vusercontent.net.evil.com"))
        finally:
            if old is None:
                os.environ.pop("VA_CORS_ORIGINS")
            else:
                os.environ["VA_CORS_ORIGINS"] = old

    def test_defaults_take_the_dev_servers_and_the_desktop_app(self):
        old = os.environ.pop("VA_CORS_ORIGINS", None)
        try:
            for origin in ("http://localhost:3417", "http://localhost:3000", "http://127.0.0.1:5173", "http://tauri.localhost",
                           "https://tauri.localhost", "tauri://localhost"):
                self.assertTrue(origin_allowed(origin), origin)
            for origin in ("http://tauri.localhost:8080", "http://evil.localhost", "tauri://evil",
                           "https://evil.example", ""):
                self.assertFalse(origin_allowed(origin), origin)
        finally:
            if old is not None:
                os.environ["VA_CORS_ORIGINS"] = old


class RootsTest(unittest.TestCase):
    def test_defaults_take_home_and_the_apps_recordings(self):
        old = os.environ.pop("VA_ALLOWED_ROOTS", None)
        try:
            roots = allowed_roots()
            self.assertIn(Path.home().resolve(), roots)
            self.assertIn((Path(tempfile.gettempdir()) / "recording-analyzer").resolve(), roots)
        finally:
            if old is not None:
                os.environ["VA_ALLOWED_ROOTS"] = old


if __name__ == "__main__":
    unittest.main()
