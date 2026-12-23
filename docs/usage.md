# Usage guide

Running, stopping, mounts, permissions, outputs, and conversion behavior.

[Quick start](../README.md) · [Configuration](configuration.md) · [Resources](resources.md)

## Inputs and project layout

Go to the project directory containing `idat_files/`. It can be anywhere on the
Docker host, including a mounted NAS; it does not need to be in this repository.
Each sample requires uncompressed `*_Grn.idat` and `*_Red.idat` files for GSA
v3.0. Logs are stored **per project** in `<project_directory>/logs/idat2vcf/`;
create it before running.

```text
project_folder/
├── idat_files/
│   ├── BARCODE_R01C01_Grn.idat
│   └── BARCODE_R01C01_Red.idat
└── logs/idat2vcf/
```

## Public sample data

To try the pipeline without your own data, fetch one public IDAT pair:

```bash
scripts/fetch_sample_data.sh ~/idat2vcf-sample   # default: ./idat2vcf-sample
cd ~/idat2vcf-sample
```

The script downloads about 10 MB from NCBI GEO, verifies pinned SHA-256
checksums, decompresses the files, and writes
`idat_files/208358440099_R01C01_{Grn,Red}.idat` plus an empty `logs/idat2vcf/`.
It never replaces existing files. Then run the commands below from that
directory.

| Property | Value |
| --- | --- |
| Source | GEO series [GSE272121](https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE272121), sample [GSM8393537](https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSM8393537) ("NHA, vial 1") |
| Material | Normal human astrocytes, a commercial primary cell line (not a patient sample) |
| Array | GSA v3.0-based BeadChip whose IDATs carry every GSA v3.0 bead address; the GSA v3.0 A2 bundle converts it |
| Expected result | 1 sample, 653,817 records, GTC call rate 99.27% |

The renamed files drop the `GSM8393537_` prefix because the upstream plugin
allows at most two underscores in IDAT filenames. With a single sample,
`gtc2vcf` prints a harmless recommendation to convert multiple GTC files at
once. GEO data are publicly available; cite the series if you use it beyond
testing.

## Invocation modes

The image entrypoint selects the conversion script; arguments after the image
name are pipeline arguments. `--help` describes all of them.

### Default: save the log and show the final status

```bash
# Run from the project directory containing idat_files/.
project_code=$(basename -- "$PWD")
project_code=${project_code^^}
log_directory="$PWD/logs/idat2vcf"
mkdir -p "$log_directory"

docker run --rm --init --platform linux/amd64 \
  --network none --cap-drop ALL --security-opt no-new-privileges \
  -e HOST_LOG_DIR="$log_directory" \
  -v "$log_directory:/container_logs" \
  -v "$PWD:/data" \
  idat2vcf:local "$project_code"
```

The foreground command waits, saves all pipeline events/tool output in a
persistent log, and prints one final status line:

```text
SUCCESS: PROJECT_001 completed. Log: /home/you/project_001/logs/idat2vcf/PROJECT_001_<timestamp>_<suffix>.log
```

Failure returns a nonzero exit code and prints `FAILED`, the project code, exit
status, and the full log path on stderr. The path shown is the **host system
path**. The documented commands pass it explicitly with
`-e HOST_LOG_DIR="$log_directory"`, which is reliable for every mount layout,
including NAS storage. Without it, the pipeline reads the bind-mount source from
`/proc/self/mountinfo` as a best-effort fallback and shows the container path
when the source cannot be resolved. The final status follows cleanup and log
draining and is independent of `LOG_LEVEL` severity filtering. Argument/help
errors and inability to create a log are reported directly before conversion
begins.

### Show live logs with --verbose

```bash
docker run --rm --init --platform linux/amd64 \
  --network none --cap-drop ALL --security-opt no-new-privileges \
  -e HOST_LOG_DIR="$log_directory" \
  -v "$log_directory:/container_logs" \
  -v "$PWD:/data" \
  idat2vcf:local --verbose "$project_code"
```

`--verbose` streams the same events and raw tool diagnostics saved to the log,
followed by the final summary. It may also appear after the project code.

### Detached execution

```bash
docker run -d --rm --init --platform linux/amd64 \
  --network none --cap-drop ALL --security-opt no-new-privileges \
  --name "idat2vcf-${project_code}" \
  -e HOST_LOG_DIR="$log_directory" \
  -v "$log_directory:/container_logs" \
  -v "$PWD:/data" \
  idat2vcf:local --verbose "$project_code"

docker logs -f "idat2vcf-${project_code}"
```

With `-d`, Docker immediately returns a container ID rather than waiting to print
completion status. Use foreground execution for a direct completion/exit status
in the invoking shell. Detached runs can be quiet or verbose: `docker logs` shows
the selected console output (summary only in quiet mode). `--rm` removes the
completed container; the mounted log remains available afterward. This batch job
does not need `-i` or `-t`.

## Project codes

Project codes must start with a letter/digit and contain only letters, digits,
dot, underscore, or hyphen. If the directory name is unsuitable, set an explicit
value such as `project_code=PROJECT_001` instead of deriving it from the
directory. Use a new project code for each output set; existing outputs are
never replaced (see [outputs](#outputs)); pass `--force` to move a complete
existing set aside and replace it.

## Additional run options

- `--dry-run`: validate arguments, mounts, resources, plugins, the project
  lock, input pairing, and any existing outputs, then exit without
  converting. Unlike a real run, which stops at the first blocking problem,
  the dry run records every finding in one pass: the log renders a grouped
  check table (`== section ==` headers with one `[ OK ]`, `[WARN]`,
  `[SKIP]`, or `[FAIL]` line per check) ending with a summary tally such as
  `PROJECT preflight: 14 ok, 0 warnings, 0 failed`. The exit status follows
  the tally: any failed check fails the dry run, while warning-only findings
  pass. Existing outputs are reported as a console `NOTE` (with the
  `--force`/`--recover` action a real run would need) and a `[WARN]` record
  instead of failing the dry run.
- `--force`: move an existing **complete** output set into a retained
  `.PROJECT_CODE.idat2vcf.replaced.*` directory and convert again. The
  replaced files are never deleted.
- `--recover`: move a **partial** output set (left by an interrupted
  publication) aside the same way, then convert. Without it, a partial set
  fails the run with an actionable message.
- `--threads N` / `IDAT2VCF_THREADS=N`: parallelize the bcftools stages that
  support it (currently normalization/compression). The default `0` keeps
  every stage single-threaded; `+gtc2vcf` and `sort` have no thread option.
- `--version`: print the pipeline version and exit.
- `SORT_TMPDIR=<dir>`: write `bcftools sort` scratch files to a local
  directory instead of the project mount, avoiding slow NAS writes during
  sorting. The directory must already exist and be writable.
- Optional `idat_files/idat_checksums.sha256`: when present, every IDAT file
  is checksum-verified before conversion starts.

## Stopping a run

Ctrl+C (foreground) and `docker stop` terminate the conversion promptly. The
pipeline kills its tool processes, retains the run's intermediate directory,
releases the project lock, and records the interruption in the log. Ctrl+C
reports exit status 130; `docker stop` (SIGTERM) reports 143. Remove a retained
hidden `.PROJECT_CODE.idat2vcf.*` working directory manually once no run is
active.

## Mounts, permissions, and storage

Two mounts supply the project data and its log directory:
`-v "$PWD:/data"` reads `$PWD/idat_files/` and writes results directly into
`$PWD`; `-v "$log_directory:/container_logs"` stores run logs under
`$PWD/logs/idat2vcf/`. Both filesystems must be accessible to Docker and
writable by the mapped user. This applies to local disks and mounted NAS storage
alike. Intermediates and sorting files use the project filesystem, so its
storage performance affects runs. A centralized alternative such as
`-v "$HOME/container_logs:/container_logs"` (with matching `HOST_LOG_DIR`) also
works if you prefer logs outside the projects.

This command is suitable for **rootless Docker**, where the default container
root user maps to your host account and produces host-owned outputs. Do not add
your host numeric UID with `--user` under rootless Docker: that selects a
different mapped user and can prevent writes to the mounted directories.

For **rootful Docker**, add `--user "$(id -u):$(id -g)"` to keep host outputs
owned by your account; otherwise the default command runs as root and writes
root-owned files. With the hardened flags above, `--user` is **required** on
rootful Docker: with all capabilities dropped, root can no longer write into a
user-owned project directory and the run fails with permission denied. This
follows from kernel permission rules and holds regardless of the flags; both
output and log directories must be writable by the mapped user. The optional
`--init` adds signal forwarding to its child and reaps
orphaned processes; it does not control logging or start conversion. For an
interactive shell, use `docker run --rm -it --entrypoint bash idat2vcf:local`.

If input storage is separate from the project/output directory, an optional
extra mount such as `-v "/absolute/input/path:/data/idat_files:ro"` exposes
those inputs read-only. This nested mount may create an empty `idat_files/`
mount-point directory in the output directory. It is not needed for the standard
single-project layout.

## Output permissions

Because outputs hold human genotype data, the pipeline applies a default
`umask` of `027`: the VCF, its index, `.extra.tsv`, the QC report, and the run
log are readable only by the owning user and the file's group (`0640`), not by
other users. A umask that leaves the outputs world-readable (such as
`IDAT2VCF_UMASK=000` or `022`) still runs, but emits a console `NOTE` and a
`WARNING` in the log recommending a group-only umask. Under **rootful Docker**
the files' group is the run's **primary** group
only; `--group-add` adds a supplementary group, which new files do not use. To
share results with a host group, run with
`--user "$(id -u):<shared-gid>"`, make the project directory setgid with a
shared group, or widen access with `-e IDAT2VCF_UMASK=022`. The `IDAT2VCF_UMASK`
setting takes exactly three or four octal digits, such as `027` or `0022`;
anything else fails the run before any files are created.

## Outputs

- `$PWD/PROJECT_CODE.vcf.gz`
- `$PWD/PROJECT_CODE.vcf.gz.csi`
- `$PWD/PROJECT_CODE.extra.tsv`: per-sample GTC metadata
- `$PWD/PROJECT_CODE.qc.json`: machine-readable run summary (sample counts,
  indexed vs expected record counts, bcftools version, completion time)
- `$PWD/logs/idat2vcf/PROJECT_CODE_<UTC timestamp>_<unique suffix>.log`

Renaming IDATs with sample aliases changes the filename-derived VCF sample
IDs; prefer [`--sample-map`](#sample-renaming), which publishes project
sample names without touching the inputs. Neither approach removes embedded
barcode/array-position metadata from the binary
inputs. Treat `.extra.tsv` as sensitive: its 36 columns include `sample_name`,
`sample_plate`, `sample_well`, `scanner_name`, `scanner_username`, `scan_date`,
`sentrix_barcode`, and `computed_gender`. See
[output permissions](#output-permissions) for who can read these files.
Inputs and generated outputs/logs are excluded from Git.

The script refuses to replace any existing output. It uses a per-project lock,
a unique working directory under `/data`, and only the GTCs from that run.
Successful runs remove their working directory. Failed runs preserve it and log
its location. Existing `/data/gtc_files` directories are not used.

Outputs are staged and validated before publication. Publication is guarded
by a `.PROJECT_CODE.idat2vcf.publishing` marker: if a run is interrupted
between the staged renames, the next run detects the partial set, explains
exactly which files remain, and offers `--recover` to move the partial set
aside before converting again. A stale marker with a complete output set is
removed with a logged warning. Replaced files moved aside by `--force` or
`--recover` are kept in `.PROJECT_CODE.idat2vcf.replaced.*` directories and
are never deleted automatically.

## Sample renaming

IDAT filenames carry Sentrix barcodes, and the conversion derives VCF sample
IDs from them (`208358440099_R01C01_Grn.idat` → `208358440099_R01C01`). To
publish project sample names instead, pass a two-column tab-separated map
with `--sample-map`:

```text
208358440099_R01C01	PT-001
208358440099_R01C02	PT-002
```

```bash
docker run --rm --init --platform linux/amd64 \
  --network none --cap-drop ALL --security-opt no-new-privileges \
  -e HOST_LOG_DIR="$log_directory" \
  -v "$log_directory:/container_logs" \
  -v "$PWD:/data" \
  idat2vcf:local --sample-map /data/sample_map.tsv "$project_code"
```

Place the map inside the project directory (mounted at `/data`) and pass its
container path. Blank lines and `#` comment lines are skipped. The map is
validated before any conversion work:

- Every input sample must have a mapping; a missing entry fails the run and
  appears as a failed check in `--dry-run`.
- Entries matching no input sample are ignored with a console `NOTE` and a
  logged warning, so one cohort map can serve projects that convert only a
  subset of its IDATs.
- Target names follow the project-code charset (letters, digits, dot,
  underscore, hyphen): the VCF header format forbids whitespace in sample
  names.
- Duplicate sample IDs and duplicate target names fail the run.

Renaming is applied with `bcftools reheader` after sorting and
normalization, the CSI index is regenerated, and every guard (sample count,
record count, header readability) then validates the exact renamed artifact
before the staged publication — a rename that lost or duplicated a sample
cannot publish. `.extra.tsv` keeps its layout: its `sample_name` column is
renamed with the same map, while the `gtc` column keeps the original
filename-derived identifier as provenance. `PROJECT.qc.json` records the
applied map's basename and the renamed count (`"sample_map"`,
`"samples_renamed"`). Runs without `--sample-map` are unchanged: sample
names stay filename-derived and `qc.json` carries no map fields.

## Conversion behavior

The conversion follows the upstream pipeline:

1. Call genotypes from IDAT pairs with `bcftools +idat2gtc`.
2. Convert the run's GTC files jointly with `bcftools +gtc2vcf`.
3. Sort and normalize against the GRCh38 reference and write a CSI index.

`bcftools norm -c x` **excludes reference-mismatching records**. Review
conversion and normalization diagnostics in the log. Duplicates are not
automatically removed. Sample names follow the upstream default (GTC
filenames) unless `--sample-map` renames them before publication.
No additional sample/variant QC filtering is applied. Genotype correctness and
sample identity should be checked with representative inputs before production
use.

The pipeline preflights the input pairing: every top-level `*_Grn.idat` must
have a same-directory `*_Red.idat` match, and the counts must agree, so mistakes
fail before genotyping starts. Symlinked IDAT files are followed and count like
the files they reference; broken symlinks are warned about and ignored. The
search is top-level only because the upstream
plugin does not recurse into subdirectories. Files not following the `_Grn/_Red`
naming are warned about (in the log and as a console `NOTE`) and ignored. Two
sample-integrity guards run during conversion: the generated GTC count must
equal the IDAT pair count, and the VCF header must carry one sample per pair
(`bcftools query -l`), so a partially successful batch cannot silently publish
a VCF with missing samples. After
conversion, the indexed record count is compared with the validated count for
the pinned bundle (653,817); a deviation logs a `WARNING` and a console `NOTE`,
and with `EXPECTED_VCF_RECORDS_STRICT` set it fails the run before publication
with the dedicated exit status **65** (`EX_DATAERR`), distinguishable from a
crash. The count reported by `bcftools index -n` is validated as a canonical
decimal integer before the comparison.
