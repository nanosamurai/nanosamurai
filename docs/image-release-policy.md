# Image release policy

The Compose defaults use immutable `sha-<full-git-sha>` tags for all nanosamurai
service images. A pin identifies both the service source revision and the image
that passed its publication workflow. These checked-in pins are the primary
image-selection mechanism for the evaluator. Image environment variables are
optional overrides for local development, evaluation of another immutable
release, or rollback; users do not need to set them for the normal quickstart.

The BFF pin also includes its registry digest. It selects the release from
[BFF PR #194](https://github.com/nanosamurai/samuraibff/pull/194), with the fixed
amd64 Temurin `21.0.13.1+2` runtime for CVE-2026-114938. An existing
`SAMURAIBFF_IMAGE` override takes precedence; update or remove an older override
to select this release. Application settings and database migrations are unchanged.

Persistor also pins the published digest. Its amd64 image runs Clojure 1.12.3
on Temurin `21.0.13.1+2` and disables Base64 intrinsics at startup. If your
`.env` sets `SAMURAIPERSISTOR_IMAGE`, update or remove that override to use
the patched release. [Persistor PR #41](https://github.com/nanosamurai/samuraipersistor/pull/41)

The December 2026 qualification pulled the digest anonymously and checked the
base and observability Compose configurations. In an isolated base-stack test,
Persistor returned ready and stored a synthetic final transcript from Kafka in
PostgreSQL.

Keep local source-build image selections and enrollment calibration in the
ignored `.env` or `docker-compose.local-asr.yml`, selected explicitly with `-f`.
Do not commit these machine-local overrides or promote newly built images into
the default pins as part of provider development. The base stack, the Whisper
overlay, and the Qwen realtime overlay use release pins. The Qwen worker overlay
has only a source-build recipe; promoting it requires a separate release change
after the checks below. The base stack's `workflow-runner` uses a release pin
like the other services; the Ollama overlay uses an explicit Ollama version.

Before updating a default pin:

1. Confirm CI and the image-publication workflow succeeded for the source SHA.
2. Pull the exact tag from GHCR.
3. Validate the default Compose model and the observability override.
4. Run the applicable smoke-test tiers.
5. Verify the package can be pulled anonymously before announcing the release.
6. Update the rollout record with the tested SHAs and known limitations.

Infrastructure images use explicit version tags rather than `latest`. Automated
dependency updates must still pass the same Compose and smoke validation.

Future stable releases may add semantic-version tags. An `edge` tag may be
provided for convenience, but it must never be the default in this repository.
