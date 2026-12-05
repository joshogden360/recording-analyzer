"""Show several models the same stretch of a recording, with the same prompt, and compare what they log.

    python tools/compare_models.py VIDEO --start 06:00 --end 12:00 \
        --models gemini-4-neon,gemini-4-hydrogen,gemini-3.8-flash --context "What the app is"

Writes <out>/<model>.json (each model's log), prompt.txt and calls.jsonl, and prints one line per
model: seconds, tokens, cost, events and observations. This is how the depths in models.py were
chosen; run it again when new models appear, on a stretch where you know what went wrong.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from video_analysis import config, prompts  # noqa: E402
from video_analysis.llm import GeminiLLM  # noqa: E402
from video_analysis.probe import SILENT_PEAK_DB, audio_levels, ensure_uploadable, probe  # noqa: E402
from video_analysis.schema import ChunkLog, gemini_schema, lenient  # noqa: E402
from video_analysis.settings import Settings, resolve  # noqa: E402


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("video")
    ap.add_argument("--models", required=True, help="comma-separated model ids")
    ap.add_argument("--start", default="0", help="MM:SS or seconds")
    ap.add_argument("--end", help="MM:SS or seconds (default: 6 minutes after --start)")
    ap.add_argument("--fps", type=float, default=1.0)
    ap.add_argument("--context", default="")
    ap.add_argument("--device", default="auto", choices=["auto", "mobile", "tablet", "desktop"])
    ap.add_argument("--out", default="model-comparison")
    args = ap.parse_args()

    info = probe(args.video)
    r = resolve(Settings(start=args.start, end=args.end, context=args.context, device=args.device, fps=args.fps),
                info)
    start = r.start_s
    end = min(r.end_s, start + 360) if args.end is None else r.end_s
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    levels = audio_levels(args.video, start, end) if info["has_audio"] else {"peak_db": None}
    silent = levels["peak_db"] is None or levels["peak_db"] <= SILENT_PEAK_DB
    prompt = prompts.clip_prompt(r, start, end, silent=silent)
    (out / "prompt.txt").write_text(prompt, encoding="utf-8")
    llm = GeminiLLM(config.api_key(), calls_log=out / "calls.jsonl")
    path, mime = ensure_uploadable(Path(args.video), info, out)
    t0 = time.time()
    ref = llm.upload(path, mime)
    print(f"upload: {'reused' if ref['reused'] else 'new'}, {time.time() - t0:.0f} s", flush=True)
    schema = gemini_schema(ChunkLog)

    def one(model: str) -> None:
        t = time.time()
        try:
            raw, rec = llm.generate(model, [llm.video_part(ref, start, end, args.fps), prompt], schema=schema,
                                    label=f"compare {model}", stage="watch")
        except Exception as exc:  # report every model, whatever one of them does
            print(f"{model}: FAILED {type(exc).__name__}: {str(exc)[:300]}", flush=True)
            return
        log = lenient(ChunkLog, raw).model_dump()
        (out / f"{model}.json").write_text(json.dumps(log, indent=1, ensure_ascii=False), encoding="utf-8")
        cost = f"${rec['cost_usd']:.2f}" if rec.get("cost_usd") is not None else "unknown cost"
        print(f"{model}: {time.time() - t:.0f} s, {rec['tokens_in']} in, {rec['tokens_out']} out, {cost}, "
              f"{len(log['events'])} events, {len(log['observations'])} observations", flush=True)

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    with ThreadPoolExecutor(len(models)) as pool:
        list(pool.map(one, models))
    print(f"Logs in {out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
