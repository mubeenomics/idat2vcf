# Validation status

Validated locally on 2026-11-09 with public sample data that anyone can
download and rerun; revalidated on 2026-12-01 for pipeline 1.1.0 and on
2026-12-23 for pipelines 1.2.0 and 1.3.0 as described below.

[Contributing](CONTRIBUTING.md) · [Quick start](README.md)

## Revalidated image (2026-12-23, pipeline 1.3.0)

- `idat2vcf:1.3.0` `sha256:9b95fa332c98c0e9d0a438f543f99857bb508582539acb51c782992819f3251c`
  (5,649,827,587 bytes, image labels `1.3.0`), built with BuildKit from
  release commit `6d91f8697a1116d70e389d48d9cd5cb83a81fa3f` and the same
  digest-pinned base `condaforge/miniforge3:26.9.4-0`, with bcftools **1.20**
  (package build `h8b25389_1`) and htslib **1.24** (`ha79157c_0`) — the base,
  conda, and checksum-verified resource layers are again the exact validated
  layers, reused from the local BuildKit cache; only the pipeline script,
  vendored logshuru v2.3.0, notices, and version labels were rebuilt.
- Container `--help`, `--version` (reports `idat2vcf 1.3.0`), and plugin
  listing verified in the image, and the extended real-bcftools smoke test
  (`tests/smoke_bcftools.sh`, now covering the `reheader` +
  index-regeneration renaming stage, including a region query through the
  regenerated index) passes **inside the image** with the pinned bcftools
  1.20.
- The public sample converted three ways with the documented hardened
  command on rootless Docker:
  - **Unmapped:** byte-identical to the validated 1.2.0 outputs — VCF
    SHA-256 `a017a9cfdc868642e598f03e4dc2052453aad28edc44d653ce817616473e0617`,
    CSI `b5aef32e4363ec4aa3a4903c7ca04708a477a9f769aa4320196c2eb33dff3296` —
    with the barcode sample name and no map fields in `PROJECT.qc.json`, so
    default behavior is unchanged by the release.
  - **Mapped** (`--sample-map` renaming `208358440099_R01C01` to
    `NHA-VIAL1`): the published VCF carries exactly the renamed sample,
    653,817 indexed records, a 217-record index-backed query of
    `chr1:1000000-2000000` through the regenerated index, `0640` outputs,
    `PROJECT.qc.json` recording `"sample_map":"sample_map.tsv"` and
    `"samples_renamed":1`, and an `.extra.tsv` whose `sample_name` is
    renamed while the `gtc` column keeps the barcode and every other column
    matches the unmapped copy except the tool-recorded `autocall_date`.
  - **Repeatable:** a `--force` remapped rerun reproduced the mapped VCF
    and CSI byte-for-byte (SHA-256
    `717cdd9afff94c5eecbee38a64bf1c50fe0fc6e5e003a976e2264a97a52857f8` and
    `6c02a760b8ad878072d858ee696f643072bdf5d48147375917a9891fe51f8f5e`)
    with the replaced set retained.
- Dry-run gates with the map: a valid map reports
  **15 ok, 0 warnings, 0 failed** including the coverage check; a map with a
  duplicate sample ID, a duplicate target, and a missing coverage entry
  records all three failures plus the unused-entry warning in one pass and
  exits 1.

## Previously validated image (2026-12-23, pipeline 1.2.0)

- `idat2vcf:1.2.0` `sha256:005462bdd4cba279c84cf4fbe20d6ab1b241ce5cf9223bf260547336e16904b1`
  (5,649,812,810 bytes, image labels `1.2.0`), built with BuildKit from
  release commit `82c39a86a453d355b01a9b34b413ae515663162a` and the same
  digest-pinned base `condaforge/miniforge3:26.9.4-0`, with bcftools **1.20**
  (package build `h8b25389_1`) and htslib **1.24** (`ha79157c_0`) — the same
  package build strings as the 1.0.3 and 1.1.0 validations — plus the pinned
  gtc2vcf **1.20-20240927** plugins and the bundled logshuru **v2.3.0**,
  whose version and checksums are confirmed inside the image.
- BuildKit reused the local cache of the validated 1.1.0 build: the base
  image, conda environment, and checksum-verified 3.66 GB resource layers are
  the exact validated layers (the image history shows their 2026-12-01
  creation timestamps); only the vendored logger, pipeline script,
  third-party notices, and version labels were rebuilt for 1.2.0.
- Container `--help`, `--version` (reports `idat2vcf 1.2.0`), plugin listing,
  and both plugin help screens verified in the image, and the real-bcftools
  smoke test (`tests/smoke_bcftools.sh`, including the `query -l` and norm
  `--threads` checks) passes **inside the image** with the pinned bcftools
  1.20.
- The public-sample conversion (below) reproduced the validated result
  exactly: 653,817 indexed records, the one expected sample
  (`208358440099_R01C01`), a 36-column `.extra.tsv`, `PROJECT.qc.json`
  reporting `record_count_matches: true`, a 217-record index-backed query of
  `chr1:1000000-2000000`, and outputs written with mode `0640`.
- The 1.2.0 dry-run check table was exercised on the completed project: one
  pass reported **13 ok, 1 warnings, 0 failed** — the warning being the
  existing complete output set — with the summary tally deciding the
  warning-only exit 0; any failed check would exit 1.
- Behavioral checks on real data: a plain rerun refuses to replace the
  existing set (exit 1) leaving the outputs byte-unchanged; `--force` moves
  all four outputs into a retained `.PROJECT.idat2vcf.replaced.*` directory
  and reconverts to the same result.
- **Repeatability:** the initial conversion and the `--force` re-conversion
  produced **byte-identical** VCF and CSI outputs (SHA-256
  `a017a9cfdc868642e598f03e4dc2052453aad28edc44d653ce817616473e0617` and
  `b5aef32e4363ec4aa3a4903c7ca04708a477a9f769aa4320196c2eb33dff3296` in both
  sets); the `.extra.tsv` copies differ only in the tool-recorded
  `autocall_date` column.

Superseded by the 1.3.0 record above.

## Previously validated image (2026-12-01, pipeline 1.1.0)

- `idat2vcf:1.1.0` `sha256:a5f4e2050a58cd10f39d149bfc4be37e97aaa3117ed6e264908889582161e5f9`
  (5,649,797,677 bytes, image labels `1.1.0`), built with BuildKit from the
  same digest-pinned base `condaforge/miniforge3:26.9.4-0`, with bcftools
  **1.20** (package build `h8b25389_1`) and htslib **1.24** (`ha79157c_0`) —
  the same package build strings as the 1.0.3 validation — plus the pinned
  gtc2vcf **1.20-20240927** plugins and the bundled logshuru v2.2.0.
- All seven resources for this build were **freshly downloaded from their
  provider sources** (NCBI reference/index, Illumina BPM/CSV/EGT, Broad
  plugin release) and matched [`resources.sha256`](resources.sha256)
  byte-for-byte before the image build verified them again internally.
- The public-sample conversion (below) reproduced the validated result
  exactly with the 1.1.0 guards active: 653,817 indexed records, one expected
  sample (`208358440099_R01C01`) present in the VCF, a 36-column
  `.extra.tsv`, the new `PROJECT.qc.json` reporting
  `record_count_matches: true`, and outputs written with mode `0640`.
- Behavioral checks on real data: a plain rerun refuses to replace the
  existing set; `--dry-run` reports the existing complete set as a console
  `NOTE` and exits 0 without converting; `--force` moves all four outputs into
  a retained `.PROJECT.idat2vcf.replaced.*` directory and reconverts to the
  same result.
- **Repeatability:** the initial conversion and the `--force` re-conversion
  produced **byte-identical** VCF and CSI outputs (same SHA-256); the
  `.extra.tsv` copies differ only in the tool-recorded processing timestamp
  column.
- The real-bcftools smoke test (`tests/smoke_bcftools.sh`, including the
  `query -l` and norm `--threads` checks) passes **inside the image** with
  the pinned bcftools 1.20.

Superseded by the 1.2.0 record above.

## Previously validated image (2026-11-09)

- `idat2vcf:1.0.3` `sha256:2e12a620457f01e4262117dd44c3ce970e7d4f41f273489cfbbcc09dcc0ecf05`
  (4,358,855,370 bytes, image labels `1.0.3`), built from the digest-pinned base
  `condaforge/miniforge3:26.9.4-0` (Ubuntu 24.04.5 LTS), with bcftools **1.20**
  (package build `h8b25389_1`), runtime htslib **1.24** (pinned alongside
  bcftools so the tested pairing cannot silently drift), and the pinned
  gtc2vcf **1.20-20240927** plugins. Superseded by the 1.1.0 record above.

The transitive conda dependency set is not locked, so future rebuilds are not
guaranteed to be bit-identical (see [docs/resources.md](docs/resources.md)).

## Resource verification

- SHA-256 inventory of all seven files in the supplied archive
  ([resources.sha256](resources.sha256)). On 2026-12-01 all seven files were
  re-downloaded from their provider sources (NCBI reference and index,
  Illumina BPM/CSV/EGT, Broad plugin release) and matched the recorded
  checksums byte-for-byte.
- Both plugin binaries match the official
  [`gtc2vcf_1.20-20240927.zip`](https://software.broadinstitute.org/software/gtc2vcf/gtc2vcf_1.20-20240927.zip)
  release exactly.
- All 195 FASTA index entries match sequence names, lengths, byte offsets, and
  line widths recomputed from the supplied FASTA.
- All 654,027 CSV assay records declare `GenomeBuild=38`; the CSV descriptor
  names the bundled BPM, and the BPM/EGT headers identify GSA v3.0.

## Automated checks

- Bash syntax checks and ShellCheck for the pipeline, the sample-data fetch
  script, the test fixture, the smoke-test script, and the bundled first-party
  logger (sourced-library analysis enabled).
- **59** standard-library unit tests: conversion-stage failures, failed-run
  intermediate preservation, cleanup, project locks, output protection,
  output-permission umask handling (including the world-readable warning),
  quiet/verbose console modes, logger routing
  and failure semantics, prompt termination (including a second signal during
  cleanup), Grn/Red pairing preflight
  (including a nested-directory layout, which the upstream plugin does not
  support), symlinked and broken-symlink inputs, GTC/sample/index-output
  guards, record-count deviation warnings/strict mode/invalid override
  handling, partial-set detection with `--recover`, `--force`, `--dry-run`
  (including the one-pass check report and its summary tally),
  `--sample-map` (argument failures, six preflight rejection cases,
  happy-path renaming with QC/report assertions and rerun refusal, ignored
  extra entries, one-pass dry-run findings, and reheader failure
  preservation), `--version`, `--threads`/`SORT_TMPDIR`, the QC report,
  input and resource checksum verification, plugin-listing fallback, run log
  readability, and argument/help validation.
- A real-bcftools smoke test (`tests/smoke_bcftools.sh`) exercises the actual
  `sort | norm -c x | --write-index` stage and the `reheader` +
  index-regeneration renaming stage on tiny reference and VCF fixtures. In CI it
  runs with the runner's distribution bcftools, not the pinned 1.20 build;
  locally it also passed inside the validated image.
- The bundled logshuru release script and license match the recorded checksums.
  The 2026-11-09 validated image was built with logshuru v2.0.0; the 1.1.0
  revalidation above bundles logshuru v2.2.0; the current source tree and the
  1.2.0 and 1.3.0 images bundle logshuru v2.3.0, which adds the
  check-reporting layer used by `--dry-run` and the `--sample-map`
  preflight findings. Its script and license checksums are verified locally,
  in CI, and at image build time, and its version is confirmed inside those
  images.
- [CI](.github/workflows/ci.yml) runs all of these on every push and pull
  request, with a read-only `permissions` block and a SHA-pinned checkout.

## Docker integration checks

- Image build verifies resource checksums and plugin discovery/help; the
  resource archive is build-mounted and absent from the final image. The
  2026-12-01 build used BuildKit (the `RUN --mount` step requires it; a
  missing buildx CLI plugin was installed locally).
- Container help/entrypoint, plugin listing, plugin help, and `--version`
  outputs verified for the 1.1.0, 1.2.0, and 1.3.0 images (the latest
  reporting `idat2vcf 1.3.0`).

## Public sample integration (GSE272121)

The public IDAT pair fetched by `scripts/fetch_sample_data.sh` (GEO
[GSM8393537](https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSM8393537),
normal human astrocytes; see [docs/usage.md](docs/usage.md#public-sample-data))
was converted with the documented hardened command (`--network none --cap-drop
ALL --security-opt no-new-privileges`) on rootless Docker. The findings below
are from the 2026-11-09 run of image 1.0.3; the 2026-12-01 rerun of image
1.1.0 (see the revalidation record above) reproduced the same record count,
sample ID, and output permissions through the new staged publication path;
the 2026-12-23 reruns of images 1.2.0 and 1.3.0 reproduced them again, with
1.3.0 additionally validating the `--sample-map` renaming path (see the 1.3.0
record above).

- The fetch script verified both pinned download checksums, and the run's
  input checksums remained unchanged throughout.
- Both conversion stages completed; the GTC, VCF, CSI index, and per-sample
  metadata were produced. Successful runs cleaned up intermediates and locks.
- GTC call rate **99.27%**. The VCF contains the one expected sample ID
  (`208358440099_R01C01`) and **653,817** coordinate-sorted records; the full
  decoded stream matches the CSI count, and an index-backed query of
  `chr1:1000000-2000000` returned 217 records. The record count matches the
  bundle's validated value, so the deviation guard stays silent.
- 650,108 records carry a GT FORMAT field (the remainder omit GT for
  intensity-only probes); 99.27% of them have a called genotype.
- Conversion reported 654,027 input loci, 0 missing-reference, and 210 skipped;
  normalization realigned 1,337 records and excluded 0 for reference mismatch.
- **Output permissions:** the VCF, index, `.extra.tsv`, and run log were
  written with mode `0640` under the default umask `027`.
- **Repeatability:** a detached `--verbose` run under a new project code
  produced records with an identical digest. A same-prefix rerun was refused
  with existing output checksums unchanged and the lock released.
- **Deviation visibility:** an induced record-count deviation is reported both
  in the log and as a console `NOTE` in quiet mode; with
  `EXPECTED_VCF_RECORDS_STRICT` set it fails the run before publication with
  the dedicated exit status 65. A non-numeric `EXPECTED_VCF_RECORDS` is
  rejected at startup before any files or logs are created.
- **Interruption:** `docker stop` during conversion exited 143, retained
  intermediates, released the lock, and logged the termination.
- **Console modes:** quiet runs print one final status line; verbose runs
  stream diagnostics without the version banner; logs are written per project
  to `logs/idat2vcf/` with host-path status lines.

## Scope and caveats

- These checks verify technical conversion, filename-derived sample IDs, and
  repeatability. No independent truth genotypes were available for concordance
  or biological identity verification.
- The public sample was run on a GSA v3.0-based BeadChip whose IDATs contain
  every GSA v3.0 bead address. It exercises a single-sample conversion; joint
  multi-sample conversion is covered by the orchestration tests, not by this
  dataset.
- Only the documented GRCh38 bundle is validated; GRCh37 support is not
  implemented.
- Rootful Docker and NAS-backed mounts were not integration-tested; rootless
  Docker was retested on 2026-12-01 with image 1.1.0 and on 2026-12-23 with
  images 1.2.0 and 1.3.0. The
  documented `HOST_LOG_DIR` setting is the reliable path display for any mount
  layout.
