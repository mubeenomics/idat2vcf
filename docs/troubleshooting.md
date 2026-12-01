# Troubleshooting

[Usage](usage.md) · [Configuration](configuration.md) · [Quick start](../README.md)

- **Cannot connect to Docker daemon:** start the appropriate Docker service
  before building or running.
- **Checksum failure:** use the exact resource versions documented in
  [resources.md](resources.md); do not silently rename alternative
  references/manifests to bypass the checks. An overridden
  `IDAT2VCF_RESOURCES_DIR` that ships a `resources.sha256` manifest is
  verified at run time; the log lists the first mismatching file.
- **Plugin unavailable / loader error:** confirm an amd64 image and the pinned
  plugin/bcftools pairing. The newest upstream binaries target a different
  version. The pipeline first checks `bcftools plugin -l` and then probes
  `bcftools +idat2gtc -h` directly, so unusual listing formats only log a
  `WARNING` when the plugin still loads.
- **Existing output:** choose a new project code, or pass `--force` to move
  the complete existing set into a `.PROJECT_CODE.idat2vcf.replaced.*`
  directory and convert again. The replaced files are never deleted.
- **Partial output set / "publication marker" message:** a previous run was
  interrupted between the staged renames. Rerun with `--recover` to move the
  partial files aside automatically, or remove them manually. A stale
  `.PROJECT_CODE.idat2vcf.publishing` marker with a complete output set is
  removed with a logged warning and is harmless.
- **Project lock exists:** check that no run is active. A force-killed
  container can leave `$PWD/.PROJECT_CODE.idat2vcf.lock`; remove that empty
  directory only after confirming the run is no longer active. Signals during
  normal cleanup are ignored, so Ctrl+C or `docker stop` no longer leak the
  lock.
- **Record-count deviation (`NOTE: Indexed record count ... differs`):** the
  reference/manifest pairing likely does not match the validated bundle.
  Check the resource directory, review `bcftools norm` diagnostics in the log
  (mismatching REF records are excluded by `-c x`), and use
  `EXPECTED_VCF_RECORDS_STRICT=1` if you want a mismatch to fail the run
  before publication with exit status 65.
- **"Generated N GTC files but M IDAT pair(s) were provided" or "VCF contains
  N sample(s) but M IDAT pair(s)":** the genotyping batch was partially
  successful or the conversion lost samples. The run fails before publication;
  inspect the retained working directory and the bcftools diagnostics in the
  log before rerunning.
- **Unexpected record count output:** `bcftools index -n` printed something
  other than a canonical decimal integer. Confirm the bcftools build and
  re-run; the guard refuses to compare malformed counts.
- **World-readable output warning:** `IDAT2VCF_UMASK` is set to a mode (such
  as `000` or `022`) that lets other users read genotype data. Prefer the
  default `027` or another group-only umask.
- **Unpaired/broken IDAT files:** every `*_Grn.idat` needs a same-directory
  `*_Red.idat`. Symlinked files are followed; broken symlinks and nonstandard
  names are warned about and ignored. Nested subdirectories are not searched.
- **Input checksum failure:** when `idat_files/idat_checksums.sha256` exists,
  every listed file is verified before conversion. Regenerate the manifest
  after legitimately editing inputs, or remove it to skip the check.
- **Slow sorting on NAS mounts:** set `SORT_TMPDIR` to a writable directory on
  fast local storage so `bcftools sort` writes its scratch files there.
- **Conversion failed:** inspect the log and preserved hidden working
  directory. These intermediates can be removed manually when no longer
  needed. A failed stage is reported once in the log with its exit status.
