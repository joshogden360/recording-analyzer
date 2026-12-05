"""Command line: python va.py run <video> | probe <video> | serve | models"""
from __future__ import annotations

import argparse
import json
import sys
import threading

from . import config
from .jobs import JobStore, Runner
from .models import DEFAULT_DEPTH, PRESETS, PRICES, price_for
from .plan import estimate
from .probe import guess_device, probe
from .settings import FOCUS, Settings, resolve
from .timecode import fmt


def _settings(args) -> Settings:
    context = args.context or ""
    if args.context_file:
        with open(args.context_file, encoding="utf-8") as f:
            context = (context + "\n" + f.read()).strip()
    return Settings(depth=args.depth, device=args.device, context=context,
                    focus=args.focus.split(",") if args.focus else list(FOCUS),
                    start=args.start, end=args.end, model=args.model, fps=args.fps, verify=args.verify)


def cmd_run(args) -> int:
    store = JobStore()
    settings = _settings(args)
    source = store.resolve_source({"path": args.video}, check_roots=False)
    job = store.create(source, settings.model_dump(exclude_none=True))
    out = store.job_dir(job["id"])
    print(f"Job {job['id']}\n  {out}", flush=True)
    last = {"message": None}

    def echo(stage, pct, message):
        if message != last["message"]:
            last["message"] = message
            print(f"[{pct * 100:3.0f}%] {message}", flush=True)

    runner = Runner(store)
    cancel = threading.Event()
    box = {}
    worker = threading.Thread(target=lambda: box.update(job=runner.run(job["id"], cancel, echo)), daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.5)
    except KeyboardInterrupt:
        print("Canceling after the current step...", flush=True)
        cancel.set()
        worker.join()
    job = box.get("job") or store.get(job["id"])
    if job["status"] != "done":
        print(f"{job['status']}: {job.get('error') or job.get('message')}", flush=True)
        return 1
    s = job["summary"]
    counts = ", ".join(f"{n} {sev}" for sev, n in s["counts"].items() if n)
    print(f"\n{s['issues']} issues ({counts or 'none'}); {s['dismissed']} dismissed on re-watch; "
          f"${s['cost_usd']:.2f}; {s['seconds'] / 60:.1f} min")
    print(f"  {out / 'report.md'}\n  {out / 'result.json'}")
    return 0


def cmd_probe(args) -> int:
    info = probe(args.video)
    guess = guess_device(info["width"], info["height"])
    print(f"{info['name']}: {fmt(info['duration_s'])}, {info['width']}×{info['height']} @ {info['fps']:g} fps, "
          f"{info['size_bytes'] / 1e6:.0f} MB, audio: {'yes' if info['has_audio'] else 'none'}")
    print(f"Device guess: {guess['type']} ({guess['reason']}, {guess['confidence']} confidence)")
    for depth in PRESETS:
        e = estimate(resolve(Settings(depth=depth), info), info["size_bytes"], has_audio=info["has_audio"])
        cost = f"${e['cost_usd']:.2f}" if e["cost_usd"] is not None else "unknown cost"
        print(f"  {depth:9s} {e['model']:24s} {e['clips']:2d} clip(s) at {e['fps']:g} fps, about {cost}, "
              f"{e['minutes']:.0f} min")
    if args.json:
        print(json.dumps(info, indent=1))
    return 0


def cmd_serve(args) -> int:
    from .server import allowed_origins, make_server
    httpd = make_server(args.host, args.port)
    print(f"Video analysis API on http://{args.host}:{args.port}/api  (data: {config.DATA_DIR})")
    print(f"Browser origins allowed: {', '.join(allowed_origins())}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def cmd_models(args) -> int:
    for depth, p in PRESETS.items():
        print(f"{depth:9s} {p.model:24s} re-watch: {'yes' if p.verify else 'no':3s} fps {p.fps_short:g}/{p.fps_long:g}"
              f"  {p.about}")
    print()
    for model in PRICES:
        p = price_for(model)
        print(f"{model:24s} ${p.inp:.2f} in / ${p.out:.2f} out per 1M tokens")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="va", description="Find UI/UX bugs in screen recordings: Gemini "
                                     "watches the whole video, picture and narration together.")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="analyze a recording")
    run.add_argument("video")
    run.add_argument("--depth", choices=list(PRESETS), default=DEFAULT_DEPTH)
    run.add_argument("--device", choices=["auto", "mobile", "tablet", "desktop"], default="auto")
    run.add_argument("--context", help="what the app is and what you were testing")
    run.add_argument("--context-file", help="read the context from a text file")
    run.add_argument("--focus", help=f"comma list of {','.join(FOCUS)} (default: all)")
    run.add_argument("--start", help="analyze from here (MM:SS or seconds)")
    run.add_argument("--end", help="analyze up to here (MM:SS or seconds)")
    run.add_argument("--model", help="override the depth's model")
    run.add_argument("--fps", type=float, help="override frames per second")
    run.add_argument("--verify", action=argparse.BooleanOptionalAction, default=None,
                     help="re-watch each issue to confirm it (default: on for balanced and thorough)")
    run.set_defaults(func=cmd_run)

    pr = sub.add_parser("probe", help="show what a video is and what each depth would cost")
    pr.add_argument("video")
    pr.add_argument("--json", action="store_true")
    pr.set_defaults(func=cmd_probe)

    sv = sub.add_parser("serve", help="run the HTTP API for the UI")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.set_defaults(func=cmd_serve)

    sub.add_parser("models", help="list depths, models and prices").set_defaults(func=cmd_models)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
