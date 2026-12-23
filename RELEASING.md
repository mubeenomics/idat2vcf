# Releasing idat2vcf

## Version and compatibility policy

Use semantic versions and tags of the form `vMAJOR.MINOR.PATCH`.

- Major: incompatible CLI, output, exit-status, environment-configuration, or
  minimum Docker changes.
- Minor: backward-compatible features and guard changes.
- Patch: backward-compatible bug fixes.
- The pipeline version (`IDAT2VCF_VERSION`), the Dockerfile `version` and
  `org.opencontainers.image.version` labels, and the `--version` unit-test
  assertion must always agree.

The current version is `1.2.0`. There is no in-repo changelog file; the
published release notes and the commit history are the change record.

The shipped artifact is a locally built, deliberately private image: it
embeds the Illumina manifests, cluster file, and the reference genome, and
must never be pushed to a public registry. A release therefore publishes the
tag and its notes, not the image.

## Prepare

1. Review the complete changes since the previous tag and draft the release
   notes with the migrated behavior and prominent migration instructions.
2. Set `IDAT2VCF_VERSION` in `idat2vcf.docker.sh`, the `version` and
   `org.opencontainers.image.version` labels in `idat2vcf.Dockerfile`, and the
   `--version` assertion in `tests/test_pipeline.py` to the release version
   without `v`.
3. Run all checks in [CONTRIBUTING.md](CONTRIBUTING.md#local-checks): Bash
   syntax, ShellCheck, the bundled-logger checksums, the unit-test suite,
   and the real-bcftools smoke test. Confirm the hosted workflow passes for
   the release commit.
4. Review `git status`, the full diff, and recent history; commit the
   finalized release changes when authorized. Record the full 40-character
   commit SHA.

## Build the release image

Build from the exact release commit with the local resource bundle
([docs/resources.md](docs/resources.md)); BuildKit is required (the
`RUN --mount` step) along with space for the archive, the image, and
conversion intermediates (see [README](README.md)):

```bash
docker build --platform linux/amd64 -f idat2vcf.Dockerfile -t idat2vcf:VERSION .
docker image inspect idat2vcf:VERSION --format '{{.Id}} {{.Size}}'
```

The digest-pinned base fixes the platform bits and the strict channel
priority fixes bcftools/htslib, but the transitive conda dependency set is
not locked: record the built image's ID and size, and do not assume two
builds are bit-identical (see [docs/resources.md](docs/resources.md)).

## Integration checks (the release gate)

The resource archive keeps the following out of CI; every one is a release
gate and its outcome belongs in the release notes' validation section.

1. **Entrypoint:** `docker run --rm idat2vcf:VERSION --help` prints usage,
   `--version` reports the release version, and `bcftools plugin -l` inside
   the image lists both plugins.
2. **Smoke test:** run `tests/smoke_bcftools.sh` inside the image (override
   the entrypoint with `bash`) against the pinned bcftools build.
3. **Public sample:** fetch with `scripts/fetch_sample_data.sh` and convert
   with the documented hardened command; require the expected sample,
   653,817 indexed records, a `record_count_matches` QC report, and `0640`
   output permissions.
4. **Behavior:** `--dry-run` reports the full check table with its summary
   tally; a plain rerun refuses to replace outputs; `--force` reconverts to
   byte-identical VCF/CSI outputs.

Record the date, image ID, size, tool versions, and results in
[VALIDATION.md](VALIDATION.md) as a new dated section; earlier sections stay
as superseded history.

## Tag and publish

Only create/push tags or publish a GitHub release when explicitly requested.
Use an annotated version tag pointing at the verified release commit. Do not
move an existing release tag to different contents.

Publish with GitHub CLI (`gh release create`). Release notes should contain:

- The version, what changed, and any migration notes.
- The validated-on date, image ID, and size recorded in `VALIDATION.md`.
- The public-sample expectation so anyone can repeat the conversion.
- Links to the usage, resources, and validation documents at that tag.

## Verify the published release

1. Confirm the hosted workflow passes for the tagged release commit.
2. Open the published release and follow its documentation links at the new
   tag; every target must resolve.
3. Confirm `VALIDATION.md` at the tag describes the image rebuilt from that
   exact commit and that the tagged pipeline's `--version` output matches
   the release.

For subsequent development, set the next planned version in the same commit
as the feature work that warrants it, updating the pipeline version, the
image labels, and the test assertion together so the tree never documents an
image it does not build.
