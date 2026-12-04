"""Replay a demo conversation against a running stack and compare the transcripts.

Creates a session, streams the WAV over /ws/audio at real-time pace (like a
live call) with the selected realtime, refinement and final tracks, and waits
for the final transcript. Then it compares each pass with the reference JSON:
word error rate after case and punctuation normalization, missed terms, and
speaker turns. Raw outputs and the comparison go to --out. Keep that folder
out of Git. The session stays in the stack.

Needs utilities/k8s_local_smoke_test/requirements.txt. Supports only stacks
with authentication turned off, such as the default local Compose stack.
"""
from __future__ import annotations

import argparse
import json
import queue
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests
import websocket

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from utilities.k8s_local_smoke_test import _lib  # noqa: E402

FRAME_MS = 20


def words(text: str) -> list[str]:
    """Lowercase and drop punctuation. Keep decimals and apostrophes inside words."""
    text = text.lower().replace("₂", "2")
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    return [w.strip("'") for w in re.findall(r"\d+(?:\.\d+)+|[\w']+", text) if w.strip("'")]


def align(ref: list[str], hyp: list[str]) -> list[tuple[str, str, str]]:
    """Levenshtein alignment as (op, ref word, hyp word); op is ok, sub, del or ins."""
    rows, cols = len(ref) + 1, len(hyp) + 1
    cost = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        cost[i][0] = i
    for j in range(cols):
        cost[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            cost[i][j] = min(cost[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]),
                             cost[i - 1][j] + 1, cost[i][j - 1] + 1)
    ops, i, j = [], len(ref), len(hyp)
    while i or j:
        if i and j and cost[i][j] == cost[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            ops.append(("ok" if ref[i - 1] == hyp[j - 1] else "sub", ref[i - 1], hyp[j - 1]))
            i, j = i - 1, j - 1
        elif i and cost[i][j] == cost[i - 1][j] + 1:
            ops.append(("del", ref[i - 1], ""))
            i -= 1
        else:
            ops.append(("ins", "", hyp[j - 1]))
            j -= 1
    return ops[::-1]


def error_spans(ops: list[tuple[str, str, str]]) -> list[dict]:
    """Group neighbouring errors, so that '142 over 88' -> '142/88' is one entry."""
    spans, current = [], None
    for op, r, h in ops:
        if op == "ok":
            current = None
            continue
        if current is None:
            current = {"ref": [], "hyp": []}
            spans.append(current)
        if r:
            current["ref"].append(r)
        if h:
            current["hyp"].append(h)
    return [{"ref": " ".join(s["ref"]), "hyp": " ".join(s["hyp"])} for s in spans]


def contains(haystack: list[str], needle: list[str]) -> bool:
    return any(haystack[i:i + len(needle)] == needle for i in range(len(haystack) - len(needle) + 1))


def compare(reference: dict, text: str) -> dict:
    ref = words(" ".join(s["text"] for s in reference["segments"]))
    hyp = words(text)
    ops = align(ref, hyp)
    counts = {op: sum(1 for o in ops if o[0] == op) for op in ("sub", "del", "ins")}
    return {
        "wer": round((counts["sub"] + counts["del"] + counts["ins"]) / len(ref), 4),
        "reference_words": len(ref),
        "hypothesis_words": len(hyp),
        **counts,
        "missed_terms": [t for t in reference.get("terms", []) if not contains(hyp, words(t))],
        "errors": error_spans(ops),
    }


def speaker_check(reference: dict, segments: list[dict]) -> dict:
    """Map each final speaker label to the reference speaker it overlaps most."""
    def overlap(a, b):
        return max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"]))

    labelled = [s for s in segments if s.get("speaker")]
    votes: dict[str, dict[str, float]] = {}
    for seg in labelled:
        for ref in reference["segments"]:
            votes.setdefault(seg["speaker"], {}).setdefault(ref["speaker"], 0.0)
            votes[seg["speaker"]][ref["speaker"]] += overlap(seg, ref)
    mapping = {label: max(v, key=v.get) for label, v in votes.items() if v}
    correct = 0
    for ref in reference["segments"]:
        best = max(labelled, key=lambda seg: overlap(seg, ref), default=None)
        if best and overlap(best, ref) > 0 and mapping.get(best["speaker"]) == ref["speaker"]:
            correct += 1
    return {
        "speakers_found": sorted(votes),
        "label_mapping": mapping,
        "final_segments": len(segments),
        "unlabelled_segments": len(segments) - len(labelled),
        "reference_turns": len(reference["segments"]),
        "turns_with_correct_speaker": correct,
    }


def latest_windows(items: list[dict], track: str) -> list[dict]:
    """Keep the newest transcript per window of one track, in time order."""
    windows: dict[tuple, dict] = {}
    for item in items:
        if item.get("track_id") != track:
            continue
        key = (item.get("segment_start_s"), item.get("segment_end_s"))
        if key not in windows or item["event_created_at_ns"] > windows[key]["event_created_at_ns"]:
            windows[key] = item
    return sorted(windows.values(), key=lambda item: item.get("segment_start_s") or 0.0)


def flat_segments(items: list[dict]) -> list[dict]:
    return [{"start": float(seg["start_s"]), "end": float(seg["end_s"]),
             "speaker": seg.get("speaker") or "", "text": seg.get("text", "")}
            for item in items for seg in item.get("segments") or []]


def wait_ready(base: str, timeout: float) -> dict:
    deadline = time.time() + timeout
    while True:
        try:
            ready = requests.get(base + "/ready", timeout=5)
            if ready.status_code == 200 and ready.json().get("status") == "ok":
                return requests.get(base + "/api/me", timeout=10).json()
        except requests.RequestException:
            pass
        if time.time() > deadline:
            raise SystemExit(f"BFF at {base} not ready after {timeout:.0f} s")
        time.sleep(3)


def track_problems(me: dict, realtime: str | None, refinement: str | None, final: str | None) -> list[str]:
    """Check the selected tracks against GET /api/me before a session exists."""
    problems = []
    if realtime:
        available = {c.get("id"): c.get("available") for c in me.get("realtime_track_capabilities") or []}
        if realtime not in available:
            problems.append(f"realtime track {realtime!r} is not offered; offered: {sorted(available)}")
        elif not available[realtime]:
            problems.append(f"realtime track {realtime!r} is offered but not available")
    offered = {(t.get("stage"), t.get("track_id")) for t in me.get("async_tracks") or []}
    for stage, track, option in (("refined", refinement, "--refinement-track"), ("final", final, "--final-track")):
        if not track:
            problems.append(f"the stack has no default {stage} track; pass {option}")
        elif (stage, track) not in offered:
            problems.append(f"{stage} track {track!r} is not offered; offered: "
                            f"{sorted(t for s, t in offered if s == stage)}")
    return problems


def stream_realtime(ws: websocket.WebSocket, pcm: bytes, rate: int) -> None:
    """Send 20 ms frames on a fixed clock, so the stream runs at real-time pace."""
    frame = rate * FRAME_MS // 1000 * 2
    start = time.monotonic()
    for index, offset in enumerate(range(0, len(pcm), frame)):
        delay = start + index * FRAME_MS / 1000 - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        ws.send(pcm[offset:offset + frame], opcode=websocket.ABNF.OPCODE_BINARY)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reference", type=Path, required=True, help="reference JSON next to the WAV")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--realtime-track", help="defaults to the stack's default realtime track")
    parser.add_argument("--no-realtime", action="store_true", help="stream without realtime transcription")
    parser.add_argument("--refinement-track", help="defaults to the stack's default refinement track")
    parser.add_argument("--final-track", help="defaults to the stack's default final track")
    parser.add_argument("--title", help="session title; defaults to the reference title")
    parser.add_argument("--timeout", type=float, default=1200, help="seconds to wait for the final transcript")
    parser.add_argument("--out", type=Path, default=Path(".tmp/demo-replay"))
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    reference = json.loads(args.reference.read_text(encoding="utf-8"))
    pcm = _lib.read_wav_as_pcm16le(str(args.reference.with_suffix(".wav")), target_sr=16000)
    me = wait_ready(base, 600)
    # Without a track option, use the track that the stack selects for a new session.
    defaults = me.get("default_tracks") or {}
    args.realtime_track = args.realtime_track or defaults.get("realtime")
    args.refinement_track = args.refinement_track or defaults.get("refined")
    args.final_track = args.final_track or defaults.get("final")
    problems = []
    if not args.no_realtime and not args.realtime_track:
        problems.append("the stack has no default realtime track; pass --realtime-track or --no-realtime")
    problems += track_problems(me, None if args.no_realtime else args.realtime_track,
                               args.refinement_track, args.final_track)
    if problems:
        # Stop before a session exists, so that a failed replay leaves nothing behind.
        raise SystemExit("Cannot replay: " + "; ".join(problems))

    # No default webhooks or triggered workflows: a replay sends nothing out of the stack.
    created = requests.post(base + "/api/sessions", timeout=30, json={
        "title": args.title or reference["title"],
        "webhook_overrides": {"use_defaults": False, "webhook_ids": []},
        "workflow_overrides": {"use_defaults": False, "workflow_ids": []},
    })
    created.raise_for_status()
    session_id = created.json()["session_id"]
    out = args.out / f"{reference['id']}-{time.strftime('%Y%m%d-%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)
    print(f"session {session_id}; outputs in {out}")

    params = {
        "session_id": session_id, "lang": reference["language"], "sample_rate": pcm.sample_rate,
        "realtime": "false" if args.no_realtime else "true",
        "refined": "true", "refinement_tracks": args.refinement_track,
        "final": "true", "final_tracks": args.final_track, "store_recording": "true",
    }
    # Name the realtime track whenever one is known. Without it, BFF stores its
    # default realtime track in the session, even when realtime is off.
    if args.realtime_track:
        params["realtime_tracks"] = args.realtime_track
    ws_base = _lib.http_to_ws(base)
    events: queue.Queue[str] = queue.Queue()
    events_app = _lib.start_events_ws(f"{ws_base}/ws/events?session_id={urllib.parse.quote(session_id)}", events)
    time.sleep(1)
    try:
        audio = _lib.connect_audio_ws(f"{ws_base}/ws/audio?{urllib.parse.urlencode(params)}")
    except websocket.WebSocketBadStatusException as error:
        events_app.close()
        raise SystemExit(f"/ws/audio rejected the stream: HTTP {error.status_code}. Check the BFF logs.")
    started = time.monotonic()
    try:
        stream_realtime(audio, pcm.pcm16le, pcm.sample_rate)
    finally:
        audio.close()
    print(f"streamed {len(pcm.pcm16le) / 2 / pcm.sample_rate:.1f} s in {time.monotonic() - started:.1f} s")
    requests.post(f"{base}/api/sessions/{session_id}/finish", timeout=30)

    deadline, final_at, detail = time.monotonic() + args.timeout, None, {}
    while time.monotonic() < deadline:
        detail = requests.get(f"{base}/api/recordings/{session_id}", timeout=30).json()
        finals = latest_windows(detail["transcripts"]["final"], args.final_track)
        refined = latest_windows(detail["transcripts"]["refined"], args.refinement_track)
        covered = max((r.get("segment_end_s") or 0.0 for r in refined), default=0.0)
        if finals and final_at is None:
            final_at = time.monotonic()
            print(f"final transcript after {final_at - started:.0f} s")
        # The last refinement window can arrive after the final transcript.
        if finals and (covered >= reference["duration"] - 10 or time.monotonic() - final_at > 120):
            break
        time.sleep(5)
    else:
        print("timed out waiting for the final transcript")

    raw_events = []
    while not events.empty():
        message = events.get()
        try:
            raw_events.append(json.loads(message))
        except ValueError:
            raw_events.append({"raw": message})
    events_app.close()

    live = sorted((e for e in raw_events if e.get("type") == "asr" and e.get("final")
                   and e.get("track") == args.realtime_track), key=lambda e: (e["start_s"], e["seq"]))
    transcripts = detail.get("transcripts", {})
    finals = latest_windows(transcripts.get("final", []), args.final_track)
    refined = latest_windows(transcripts.get("refined", []), args.refinement_track)
    texts = {
        "realtime": " ".join(e["text"].strip() for e in live),
        "refined": " ".join(r["full_text"].strip() for r in refined),
        "final": " ".join(f["full_text"].strip() for f in finals),
    }
    comparison = {
        "session_id": session_id,
        "tracks": {"realtime": None if args.no_realtime else args.realtime_track,
                   "refined": args.refinement_track, "final": args.final_track},
        "models": {"refined": sorted({r.get("model") for r in refined}),
                   "final": [f.get("model") for f in finals]},
        "passes": {name: compare(reference, text) if text else None for name, text in texts.items()},
        "speakers": speaker_check(reference, flat_segments(finals)) if finals else None,
    }
    (out / "events.json").write_text(json.dumps(raw_events, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "recording.json").write_text(json.dumps(detail, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "transcripts.json").write_text(json.dumps(texts, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "comparison.json").write_text(json.dumps(comparison, indent=2, ensure_ascii=False), encoding="utf-8")

    for name, result in comparison["passes"].items():
        if result is None:
            print(f"{name:9} no transcript")
        else:
            print(f"{name:9} WER {result['wer']:.1%}  missed terms: {', '.join(result['missed_terms']) or '-'}")
    if comparison["speakers"]:
        s = comparison["speakers"]
        print(f"speakers  {len(s['speakers_found'])} found; {s['turns_with_correct_speaker']}/"
              f"{s['reference_turns']} turns attributed correctly")
    return 0 if finals else 1


if __name__ == "__main__":
    sys.exit(main())
