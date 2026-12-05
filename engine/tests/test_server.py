import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.fakes import FakeLLM, make_streamed_webm, make_video
from video_analysis.jobs import JobStore, Runner
from video_analysis.server import make_server


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.video = make_video(root / "clip.mp4", seconds=12, size="390x844", audio="sine")
        cls.old_env = {k: os.environ.get(k) for k in ("VA_ALLOWED_ROOTS", "VA_CORS_ORIGINS")}
        os.environ["VA_ALLOWED_ROOTS"] = str(root)
        os.environ["VA_CORS_ORIGINS"] = "http://localhost:3000"
        cls.store = JobStore(root / "data")
        cls.runner = Runner(cls.store, llm_factory=lambda out: FakeLLM())
        cls.httpd = make_server("127.0.0.1", 0, cls.store, cls.runner)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.runner.pool.shutdown(wait=True)
        for k, v in cls.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls.tmp.cleanup()

    def call(self, method, path, body=None, headers=None, raw=False):
        data, hdrs = None, dict(headers or {})
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                content = resp.read()
                return resp.status, dict(resp.headers), content if raw else json.loads(content or b"null")
        except urllib.error.HTTPError as err:
            content = err.read()
            return err.code, dict(err.headers), content if raw else json.loads(content or b"null")

    def wait(self, job_id, timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            _, _, job = self.call("GET", f"/api/jobs/{job_id}")
            if job["status"] not in ("queued", "running"):
                return job
            time.sleep(0.2)
        self.fail(f"job {job_id} did not finish")

    def test_health_and_options(self):
        status, _, body = self.call("GET", "/api/health")
        self.assertEqual((status, body["ok"]), (200, True))
        status, _, body = self.call("GET", "/api/options")
        self.assertEqual([d["id"] for d in body["depths"]], ["fast", "balanced", "thorough"])
        self.assertEqual(body["defaults"]["depth"], "balanced")
        status, _, body = self.call("GET", "/api/schema")
        self.assertIn("issues", body["result"]["properties"])

    def test_upload_analyze_and_fetch(self):
        status, _, up = self.call("POST", "/api/uploads", self.video.read_bytes(),
                                  {"Content-Type": "video/mp4", "X-Filename": "My%20Clip.mp4"})
        self.assertEqual(status, 201, up)
        self.assertEqual(up["filename"], "My Clip.mp4")
        self.assertEqual(up["suggested"]["device"]["type"], "mobile")
        self.assertEqual(set(up["suggested"]["estimates"]), {"fast", "balanced", "thorough"})

        status, _, job = self.call("POST", "/api/jobs", {"source": {"upload_id": up["upload_id"]},
                                                         "settings": {"context": "A to-do app"}})
        self.assertEqual(status, 202, job)
        job = self.wait(job["id"])
        self.assertEqual(job["status"], "done", job)
        self.assertEqual(job["summary"]["issues"], 3)

        status, _, result = self.call("GET", f"/api/jobs/{job['id']}/result")
        self.assertEqual(result["settings"]["context"], "A to-do app")
        frame = result["issues"][0]["evidence"]["frame"]
        status, headers, image = self.call("GET", f"/api/jobs/{job['id']}/{frame}", raw=True)
        self.assertEqual((status, headers["Content-Type"]), (200, "image/jpeg"))
        self.assertEqual(image[:2], b"\xff\xd8")
        status, headers, report = self.call("GET", f"/api/jobs/{job['id']}/report.md", raw=True)
        self.assertIn(b"ISS-01", report)
        status, headers, chunk = self.call("GET", f"/api/jobs/{job['id']}/video", headers={"Range": "bytes=0-99"},
                                           raw=True)
        self.assertEqual((status, len(chunk)), (206, 100))
        self.assertTrue(headers["Content-Range"].startswith("bytes 0-99/"))

        status, _, listing = self.call("GET", "/api/jobs")
        self.assertIn(job["id"], [j["id"] for j in listing["jobs"]])
        status, _, again = self.call("POST", "/api/jobs", {"source": {"job_id": job["id"]},
                                                           "settings": {"depth": "fast"}})
        self.assertEqual(self.wait(again["id"])["status"], "done")
        self.assertEqual(self.call("POST", f"/api/jobs/{job['id']}/cancel", {})[0], 409)

    def test_local_path_probe_and_estimate(self):
        status, _, body = self.call("POST", "/api/probe", {"source": {"path": str(self.video)}})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["probe"]["width"], 390)
        status, _, est = self.call("POST", "/api/estimate", {"source": {"path": str(self.video)},
                                                             "settings": {"depth": "thorough"}})
        self.assertEqual((status, est["fps"]), (200, 3))

    def test_refusals(self):
        outside = {"source": {"path": str(Path.home().anchor) + "Windows/win.ini"}}
        self.assertEqual(self.call("POST", "/api/probe", outside)[0], 403)
        self.assertEqual(self.call("POST", "/api/jobs", {"source": {"path": str(self.video)},
                                                         "settings": {"depth": "ultra"}})[0], 422)
        self.assertEqual(self.call("POST", "/api/jobs", {"source": {"path": str(self.video)},
                                                         "settings": {"start": 30}})[0], 400)
        self.assertEqual(self.call("POST", "/api/jobs", b"{}", {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.call("POST", "/api/uploads", b"not a video", {"X-Filename": "x.mp4"})[0], 415)
        self.assertEqual(self.call("GET", "/api/jobs/20260101-000000-abcdef")[0], 404)
        self.assertEqual(self.call("GET", "/api/nope")[0], 404)

    def test_browser_origins(self):
        evil = {"Origin": "https://evil.example"}
        self.assertEqual(self.call("GET", "/api/jobs", headers=evil)[0], 403)
        self.assertEqual(self.call("POST", "/api/probe", {"source": {"path": str(self.video)}}, evil)[0], 403)
        self.assertEqual(self.call("GET", "/api/jobs", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        status, headers, _ = self.call("GET", "/api/jobs", headers={"Origin": "http://localhost:3000"})
        self.assertEqual((status, headers.get("Access-Control-Allow-Origin")), (200, "http://localhost:3000"))
        # a <video> tag on the UI's page sends no Origin, only a Referer
        status, _, _ = self.call("GET", "/api/jobs", headers={"Sec-Fetch-Site": "cross-site",
                                                              "Referer": "http://localhost:3000/jobs/1"})
        self.assertEqual(status, 200)
        status, headers, _ = self.call("OPTIONS", "/api/jobs", headers={
            "Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Private-Network": "true"}, raw=True)
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Private-Network"), "true")
        self.assertEqual(self.call("OPTIONS", "/api/jobs", headers=evil, raw=True)[0], 403)

    def test_browser_recording_upload(self):
        webm = make_streamed_webm(Path(self.tmp.name) / "browser.webm", seconds=6)
        status, _, up = self.call("POST", "/api/uploads", webm.read_bytes(),
                                  {"Content-Type": "video/webm", "X-Filename": "browser-2026-12-04-16-50-00.webm"})
        self.assertEqual(status, 201, up)
        self.assertEqual(up["probe"]["duration_from"], "packets")
        self.assertAlmostEqual(up["probe"]["duration_s"], 6, delta=0.2)

    def test_evidence_names_are_checked(self):
        job = self.store.create({"kind": "path", "path": str(self.video), "name": "clip.mp4"}, {})
        for name in ("..%2Fjob.json", "job.json", "x.png"):
            self.assertEqual(self.call("GET", f"/api/jobs/{job['id']}/evidence/{name}")[0], 404, name)


if __name__ == "__main__":
    unittest.main()
