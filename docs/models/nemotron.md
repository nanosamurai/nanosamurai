# Nemotron

Nemotron 3.5 ASR provides realtime transcription. It runs by default in the
`nemotron-rtservice` service. It does not provide refined or final transcripts;
[Parakeet](parakeet.md) provides those by default.

## Model sizes and variants

The official [Nemotron 3.5 ASR streaming release](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b)
provides a **0.6B** model. It does not list a larger size for this release.

The current adapter selects `nvidia/nemotron-3.5-asr-streaming-0.6b` in Q8 format.
Q8 uses 8-bit weights; the model still has 0.6 billion parameters.
The adapter fixes the model file, revision, and checksum.
It has no model-size setting and does not select a size from available GPU memory.
Another model would require an adapter update and validation.

The model needs no Hugging Face token. The first startup downloads and verifies it.
Its license is OpenMDW-1.1; see the model card.

## Chunk size and accuracy

Nemotron transcribes the stream in chunks. A larger chunk gives the model more
context: text appears in larger steps, but it is more accurate.
`NEMOTRON_RNNT_RIGHT_CONTEXT` sets the right context in 80 ms encoder frames.
The chunk is one frame longer:

| Value | Chunk | Result |
| --- | --- | --- |
| `6` (default) | 560 ms | Most accurate setting that the current image accepts |
| `3` | 320 ms | Faster text, less accurate; the model file's own default (`-1`) |
| `1` | 160 ms | Faster text, less accurate |
| `0` | 80 ms | Fastest text, least accurate |

The model was trained with these values. The [model card](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b)
lists the error rates for each chunk size. It also lists a 1.12 s chunk (value `13`),
but the current image accepts values only up to `8`.
The service log shows the chunk size for the first stream, for example `step=560ms`.
Set the value in `.env` and repeat your `up -d` command.

## Streams and replicas

One container admits one active stream by default. To allow up to four streams to
share one model, set `NEMOTRON_RT_SERVING_MAX_SESSIONS=4` in `.env`. After active
recordings finish, run `docker compose up -d --no-deps nemotron-rtservice` to apply
the setting. The recognizer can batch work from streams as audio arrives.

`NEMOTRON_RTSERVICE_REPLICAS` sets the number of containers. Each loads its own
model into GPU memory. Two replicas with four slots each can admit up to eight
streams. Check latency and GPU memory with your speaker settings before raising
either limit. See [Troubleshooting](../troubleshooting.md) if all slots are busy.

The bundled BFF discovers new replicas while recordings are active. Existing
streams stay on their original replica. To add a second container, set
`NEMOTRON_RTSERVICE_REPLICAS=2` and run the same Compose command. Allow time
for model startup and DNS refresh before starting another call. Wait for
recordings to finish before reducing the replica count.

## Languages

Nemotron uses the session language when you select one, or detects it.
The model card lists 40 locales, including German. This stack is tested with English.
Check the results with your own audio before you use it for another language.

## Use Faster-Whisper instead of Nemotron

Add the [Whisper overlay](whisper.md#add-whisper), then add this to your ignored
`docker-compose.local-asr.yml`:

```yaml
services:
  nemotron-rtservice:
    deploy:
      replicas: 0
  samuraibff:
    environment:
      SAMURAIBFF_GRPC_REALTIME_TRACKS: faster-whisper=rtservice:50052
```

Apply the change:

```bash
docker compose -f docker-compose.yml -f docker-compose.whisper.yml -f docker-compose.local-asr.yml up -d
```

This stops Nemotron. Faster-Whisper becomes the only realtime choice.
Keep at least one realtime service available for the API readiness check.
To restore Nemotron, remove these settings and repeat the command.

## Add speaker labels

Speaker processing is off by default. To enable anonymous Sortformer labels,
set this in `.env`:

```dotenv
NEMOTRON_DIARIZATION=true
```

To match existing enrolled speakers, also set:

```dotenv
NEMOTRON_ENROLL_BACKEND=s3_manifest
```

Repeat your `up -d` command to apply the change.
Set `NEMOTRON_DIARIZATION=false` and `NEMOTRON_ENROLL_BACKEND=disabled` to turn both features off.

Nemotron and its speaker models do not need a Hugging Face token.
Sortformer supports up to four speakers per continuous stream.
Enrolled-name matching needs local calibration with separate test audio.
Nemotron does not provide word timing.

For verification, see [developer smoke tests](../smoke-tests.md#check-the-models).
For speaker limits, see [Xamurai's Nemotron guide](https://github.com/nanosamurai/xamurai/blob/master/docs/nemotron-sortformer.md).
