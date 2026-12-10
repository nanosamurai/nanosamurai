# Performance tests

Use these tests to measure how many live conversations one GPU can serve and how long a new conversation waits when a replica is added. The Community stack has three GPU processes in this configuration. Nemotron serves live audio. Separate Parakeet workers refine windows and finalize whole recordings.

## Results on one 24 GB GPU

The December 2026 measurements used a GeForce RTX 5090 Laptop GPU, driver 621.14, warm model caches, Nemotron 3.5 streaming 0.6B Q8 with right context 6, and Parakeet TDT 0.6B v3 with Sortformer. Live diarization and enrollment were disabled. All three speech images used Xamurai revision `c3b6ee4`. Two synthetic English conversations supplied the audio and references. Device-wide memory includes the desktop and all workers. The isolated load harness used 12 Kafka partitions on each worker input topic. Stock Compose and its default topic counts are suitable for the single-worker replay below.

| Test | Result |
| --- | --- |
| Native batching, four different 10 s clips | All 107 normalized words matched their single-stream controls in two runs. In the first run, the encoder processed 80 items in 23 graph uploads, including 18 at width four. The decoder also reached width four. |
| Four simultaneous 30 s clips | All four live transcripts reached the end. Each session produced one Parakeet refinement and one final. Finals appeared 1.1–3.2 s after audio ended. Peak device memory was 6,796 MiB. |
| Sustained load, one 16-slot Nemotron | 191 calls carried 8.61 hours of audio, producing 1,051 refinement windows. During the 30-minute target period, 16 live streams overlapped for 28.74 minutes in aggregate. First text p95 was 2.59 s. Time from audio end to first observed persisted final was 4.16 s at p95. Peak device memory was 8,599 MiB. |
| Synchronized burst, one 32-slot Nemotron | All 32 short streams completed on 30 s clips. The last final appeared after 15.20 s. The sustained run used 16 slots. |

**Transcript coverage matters at every load.** Across the full-length audit, all 208 saved recordings matched their source audio. All 104 cardiology finals ended at 142.88 s of 175.16 s, missing about 31 seconds of scripted speech. Two standalone Parakeet runs reproduced the same output. On that fixture, final word error rate was 26.67% and ordered refinement windows scored 3.68%. The 191-call result measures live capacity and pipeline completion. An accuracy claim for whole-recording finalization needs this regression to pass.

## Repeat the concurrent-session test

Use an idle GPU host, a clean Community checkout and free loopback ports. Start a separate Compose project. The following Bash example exercises four full-length conversations, so its completion times will differ from the 30 s clip result above. Install the replay dependencies and follow the single-session control first. [Demo recordings and replay setup](../demo-conversations.md)

```bash
export COMPOSE_BIND_IP=127.0.0.1
export NEMOTRON_RT_SERVING_MAX_SESSIONS=4 NEMOTRON_RTSERVICE_REPLICAS=1
export NEMOTRON_RNNT_RIGHT_CONTEXT=6 NEMOTRON_DIARIZATION=false NEMOTRON_ENROLL_BACKEND=disabled
docker compose -p nsperf -f docker-compose.yml up -d
python utilities/demo_conversations/replay.py --reference tests/data/demo-conversations/go-to-market-call.json --out .tmp/perf/control
```

Wait for the control to complete, then replay two copies of each fixture. Give each process its own output directory and check every exit status.

```bash
pids=()
for spec in 1:go-to-market-call 2:cardiology-consultation 3:go-to-market-call 4:cardiology-consultation; do
  python utilities/demo_conversations/replay.py \
    --reference "tests/data/demo-conversations/${spec#*:}.json" \
    --out ".tmp/perf/client-${spec%%:*}" &
  pids+=("$!")
done
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
test "$failed" -eq 0
```

Compare first text, last live audio position, refinement window count, final word timestamps and reference coverage in each replay directory. Sample `nvidia-smi` throughout and save the image digests, slot count, offered load and cache state with the results. The native graph probe has its own offline Compose project and compares one-slot and four-slot recognition directly. [Native batching measurements and repeat commands](https://github.com/nanosamurai/xamurai/blob/2b721e992a822de263770f3e54643d82b40719ae/docs/nemotron-batching.md)

## Repeat live replica discovery

Use a BFF image containing the [DNS refresh change](https://github.com/nanosamurai/samuraibff/pull/195). The Community Compose BFF pin at the time of this test was `8163543`; the measured build was `6b820da`. Set `SAMURAIBFF_IMAGE` to a locally built or published image containing the fix. For a local build, check out that revision and follow the [source build instructions](../models/source-builds.md).

1. After all replays finish, set `NEMOTRON_RT_SERVING_MAX_SESSIONS=1` and `NEMOTRON_RTSERVICE_REPLICAS=1`. Run `docker compose -p nsperf -f docker-compose.yml up -d --no-deps nemotron-rtservice samuraibff`. Record the BFF and model container IDs and start times.
2. Start the longer cardiology replay and wait for live text. While it occupies the sole slot, a second audio WebSocket should receive HTTP 503 before sending audio. Keep the first session open.
3. Run `docker compose -p nsperf -f docker-compose.yml scale --no-deps nemotron-rtservice=2`. Time the request, replica readiness, the first successful second handshake and its first text. Retry rejected handshakes with backoff. Check that the added conversation produces live text while the original is still transcribing.
4. Verify that both streams reach their audio ends and the BFF and original replica keep their IDs and start times. Once both sessions finish, scale to one with the same command and transcribe a fresh recording. Finish with `docker compose -p nsperf -f docker-compose.yml down`.

In two instrumented runs, the added replica was healthy in 6.0 and 6.1 s. The first successful handshake was observed after 28.9 and 35.3 s, and its first text after 36.7 and 43.3 s from the scale request. Both the held 140 s stream and the added 16 s stream finished. A third run of the packaged load driver reached health in 6.1 s, admitted after 27.1 s and produced first text after 34.7 s. Its post-drain scale-in and fresh 12 s stream also passed. Warm-container readiness, DNS visibility and the first word are separate costs. Provisioning a cloud GPU node, pulling its image and filling an empty cache would add further delays.
