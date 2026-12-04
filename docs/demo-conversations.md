# Demo conversations

Two synthetic English conversations support demos, screenshots and end-to-end
checks. Each one has a WAV file and a reference JSON file in
`tests/data/demo-conversations/`. [Test audio provenance](../tests/data/README.md)
records their source and licence.

| Recording | Speakers | Length |
| --- | --- | --- |
| `cardiology-consultation` | Cardiologist and patient (American English) | 2 min 55 s |
| `go-to-market-call` | Head of marketing and head of sales (British English) | 2 min 29 s |

The cardiology consultation uses specialist terms such as paroxysmal atrial
fibrillation, CHA₂DS₂-VASc score, NT-proBNP and coronary CT angiography. The
go-to-market call reviews revenue, pipeline, win rate and churn, and ends with
action items that have owners and due dates. Both conversations contain spoken
numbers, doses and percentages. All people, companies and figures are
fictional.

The reference JSON file contains the speakers, the checked terms and the
segments. Each segment has a speaker ID, start and end times in seconds, and
the canonical text.

The scripts and the generator are in the Xamurai repository. To change a
recording, follow
[demo conversations in Xamurai](https://github.com/nanosamurai/xamurai/blob/master/docs/demo-conversations.md)
and copy the new WAV and JSON files here.

## Replay a recording

`utilities/demo_conversations/replay.py` streams a recording into a running
stack like a live call and compares the transcripts with the reference. It
supports only stacks without [sign-in](authentication.md), such as the default
Compose stack.

1. Start the stack as described in [Getting started](getting-started.md) and
   wait for model startup.
2. Install the smoke-test dependencies:

   ```bash
   python -m venv .venv-smoke
   . .venv-smoke/bin/activate
   python -m pip install -r utilities/k8s_local_smoke_test/requirements.txt
   ```

   On Windows, use `.venv-smoke/Scripts/Activate.ps1` instead of the
   activation command above.

3. Replay a recording:

   ```bash
   python utilities/demo_conversations/replay.py --reference tests/data/demo-conversations/cardiology-consultation.json
   ```

The script uses `http://127.0.0.1:8000` and the stack's default realtime,
refinement and final tracks, as `GET /api/me` reports them. Change them with
`--base-url`, `--realtime-track`, `--refinement-track` and `--final-track`. Add
`--no-realtime` to stream without realtime transcription.

The script does the following:

1. It reads `/api/me` and stops when a selected track is not offered, or when
   the realtime track is not available. It stops before it creates a session,
   so a failed check leaves nothing in the stack.
2. It creates a session with the reference title. The session uses no default
   webhooks and no triggered workflows, so the replay sends no data out of the
   stack. On-demand workflows still work.
3. It streams the WAV file over `/ws/audio` as PCM16LE mono 16 kHz in 20 ms
   frames at real-time pace.
4. It closes the stream, finishes the session and waits for the final
   transcript and the last refinement window.
5. It writes `events.json`, `recording.json`, `transcripts.json` and
   `comparison.json` to `.tmp/demo-replay/<id>-<time>/`.
6. It prints the word error rate (WER) of each pass, the missed terms, and the
   speaker check.

A replay puts the same GPU load on the speech services as a live call. Run one
replay at a time.

The WER calculation lowercases the text and removes punctuation and thousands
separators. Other differences in written form count as errors, for example
`5 mg` against `5 milligrams`. Read the error list in `comparison.json` to tell
recognition errors from format differences.

The speaker check needs a final track that labels speakers. It maps each final
speaker label to the reference speaker that it overlaps most. Then it counts
the reference turns whose main label maps to the correct speaker.

The session stays in the stack for inspection. Keep replay outputs out of Git.
