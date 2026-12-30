# Contributing to idat2vcf

Testing, CI, and validation status.

[Usage](docs/usage.md) · [Quick start](README.md)

## Local checks

```bash
# bash -n parses only its first file argument, so check one file per call.
for file in idat2vcf.docker.sh scripts/fetch_sample_data.sh tests/fixtures/bcftools tests/smoke_bcftools.sh lib/logshuru/logshuru.sh; do
    bash -n "$file"
done
shellcheck -x idat2vcf.docker.sh scripts/fetch_sample_data.sh tests/fixtures/bcftools tests/smoke_bcftools.sh lib/logshuru/logshuru.sh
cd lib/logshuru && sha256sum -c SHA256SUMS && cd -
python3 -m unittest discover -s tests -v
# Em dash (U+2014) and en dash (U+2013) stay out of prose and comments.
em=$'\u2014' en=$'\u2013'
if grep -rIn -e "$em" -e "$en" --exclude-dir=.git .; then
    printf 'Em/en dashes found; rework with ASCII punctuation\n' >&2
    exit 1
fi
```

With any recent bcftools on `PATH`, also run the real-tool flag smoke test
(exercises the actual `sort | norm -c x | --write-index` stage and the
`reheader` + index-regeneration renaming stage on a tiny reference and VCF):

```bash
tests/smoke_bcftools.sh
```

The standard-library tests use a fake bcftools to test orchestration, pipeline
failure propagation, output protection, logging, and cleanup. They do not
validate biological results. A Docker build and a conversion of the public
sample (`scripts/fetch_sample_data.sh`, see
[usage](docs/usage.md#public-sample-data)) are separate integration checks.

## Continuous integration

The Bash syntax, ShellCheck, checksum, unit-test, real-bcftools smoke, and
typographic-dash checks
run automatically through GitHub Actions (`.github/workflows/ci.yml`) on
every push and pull request. The resource archive is not available in CI, so the
Docker build and the public-sample conversion remain local integration checks.

## Status

See [VALIDATION.md](VALIDATION.md) for the current validation status.
