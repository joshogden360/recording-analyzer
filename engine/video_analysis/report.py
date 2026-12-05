"""A Markdown report to read on its own or paste into an issue tracker."""
from __future__ import annotations

from .schema import SEVERITIES
from .timecode import fmt


def _cell(text: str) -> str:
    return str(text or "").replace("|", "/").replace("\n", " ")


def _span(o: dict) -> str:
    return fmt(o["start_s"]) + (f"–{fmt(o['end_s'])}" if o.get("end_s") else "")


def _when(issue: dict) -> str:
    occ = issue["occurrences"]
    if not occ:
        return "?"
    return _span(occ[0]) + (f" (+{len(occ) - 1})" if len(occ) > 1 else "")


def _issue(i: dict) -> list[str]:
    out = [f'<a id="{i["id"].lower()}"></a>', "", f"### {i['id']} · {i['title']}", ""]
    meta = [f"**{i['severity']}**", i["category"], f"confidence {i['confidence']}"]
    if i["screen"]:
        meta.append(f"on {i['screen']}")
    status = i["verification"]["status"]
    if status != "skipped":
        meta.append(f"re-watch {status}")
    out += [" · ".join(meta), ""]
    if i["occurrences"]:
        out += ["**When:** " + ", ".join(_span(o) for o in i["occurrences"]), ""]
    ev = i["evidence"]
    if ev.get("frame"):
        out += [f"![{i['id']} at {fmt(ev['frame_t'])}]({ev['frame']})", ""]
    if i["description"]:
        out += [i["description"], ""]
    if i["expected"] or i["actual"]:
        out += [f"- **Expected:** {i['expected'] or '?'}", f"- **Actual:** {i['actual'] or '?'}", ""]
    if i["repro_steps"]:
        out += ["**Steps**", ""] + [f"{n}. {s}" for n, s in enumerate(i["repro_steps"], 1)] + [""]
    if ev["on_screen_text"]:
        out += ["**On screen:** " + "; ".join(f'"{t}"' for t in ev["on_screen_text"]), ""]
    if ev["narration"]:
        out += ["**Narration:** " + " / ".join(f"“{q}”" for q in ev["narration"]), ""]
    if i["suggested_fix"]:
        out += [f"**Where to look:** {i['suggested_fix']}", ""]
    if status in ("uncertain", "failed") and i["verification"]["reason"]:
        out += [f"*Re-watch: {i['verification']['reason']}*", ""]
    return out


def render_markdown(result: dict) -> str:
    v, d, u, st = result["video"], result["device"], result["usage"], result["settings"]
    issues, dismissed = result["issues"], result["dismissed"]
    lo, hi = v["range_s"]
    facts = [f"{fmt(v['duration_s'])} recording",
             d["type"] + (f" ({d['observed']})" if d.get("observed") else "")]
    if lo > 0 or hi < v["duration_s"] - 1:
        facts.append(f"analyzed {fmt(lo)}–{fmt(hi)}")
    facts += [f"{st['depth']}: {u['model']}", f"${u['cost_usd']:.2f}", f"{u['seconds'] / 60:.0f} min"]
    lines = [f"# {v['name']}", "", " · ".join(facts), ""]
    if result["summary"]:
        lines += [result["summary"], ""]
    lines += ["**" + " · ".join(f"{result['counts'].get(s, 0)} {s}" for s in SEVERITIES) + "**", ""]
    if result["warnings"]:
        lines += [f"> {w}" for w in result["warnings"]] + [""]

    if issues:
        lines += ["| ID | Severity | Issue | When | Screen |", "|---|---|---|---|---|"]
        lines += [f"| [{i['id']}](#{i['id'].lower()}) | {i['severity']} | {_cell(i['title'])} | {_when(i)} | "
                  f"{_cell(i['screen'])} |" for i in issues]
        lines += ["", "## Issues", ""]
        for i in issues:
            lines += _issue(i)

    if result["flows"]:
        lines += ["## What the session tried", "", "| When | Task | Outcome | Note |", "|---|---|---|---|"]
        lines += [f"| {fmt(f['start_s'])}–{fmt(f['end_s'])} | {_cell(f['name'])} | {f['outcome']} | "
                  f"{_cell(f['note'])} |" for f in result["flows"]]
        lines.append("")
    if result["open_questions"]:
        lines += ["## Questions the recording can't answer", ""] + [f"- {q}" for q in result["open_questions"]]
        lines.append("")
    if dismissed:
        lines += ["## Dismissed on re-watch", "",
                  "The first pass reported these; re-watching the moment did not bear them out.", "",
                  "| ID | Reported issue | When | Why dismissed |", "|---|---|---|---|"]
        lines += [f"| {i['id']} | {_cell(i['title'])} | {_when(i)} | {_cell(i['verification']['reason'])} |"
                  for i in dismissed]
        lines.append("")
    if result["speech"]:
        lines += ["<details><summary>Narration transcript</summary>", ""]
        lines += [f"- **{fmt(s['start_s'])}** {s['text']}" for s in result["speech"]]
        lines += ["", "</details>", ""]

    lines += ["## Run", "", "| Step | Calls | Tokens in | Tokens out | Cost |", "|---|---|---|---|---|"]
    for name, s in u["by_stage"].items():
        lines.append(f"| {name} | {s['calls']} | {s['tokens_in']:,} | {s['tokens_out']:,} | ${s['cost_usd']:.3f} |")
    extra = []
    if u["upload_reused"]:
        extra.append("reused the earlier upload")
    if u["cached_steps"]:
        extra.append(f"{u['cached_steps']} step(s) reused from an earlier run")
    lines += ["", f"{st['clips']} clip(s) at {st['fps']:g} fps"
              + (f"; re-watch by {u['verify_model']} at {st['verify_fps']:g} fps" if st["verify"] else "")
              + (f"; {', '.join(extra)}" if extra else "") + "."]
    return "\n".join(lines) + "\n"
