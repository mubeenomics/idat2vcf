#!/usr/bin/env bash
# ==============================================================================
# IDAT to VCF Conversion Script for Docker Container
# ==============================================================================
# Description: Converts Illumina Infinium GSA v3.0 IDAT files to indexed GRCh38 VCF
#              using the bcftools idat2gtc and gtc2vcf plugins.
# Usage: ./idat2vcf.docker.sh [--verbose] <PROJECT_CODE>
#        docker run [mount options] idat2vcf:local [--verbose] <PROJECT_CODE>
# Requirements: bcftools + plugins, matching BPM/CSV/EGT files, FASTA + .fai index.
#               Bundled first-party logshuru v2.3.0 supplies event logging and
#               the dry-run check report.
#               The Docker build installs and verifies these resources once.
# Inputs:  ${DATA_DIR:-/data}/idat_files (paired *_Grn.idat and *_Red.idat files).
# Outputs: <PROJECT_CODE>.vcf.gz, .vcf.gz.csi, and .extra.tsv in DATA_DIR;
#          timestamped logs in ${LOG_DIR:-/container_logs}.
#          An optional --sample-map FILE renames VCF samples before publication.
# Console: Final status only by default; --verbose also streams the full run log.
# ==============================================================================

# Propagate errors through functions and pipelines; reject undefined variables.
set -Eeuo pipefail

# ==============================================================================
# CONFIGURATION AND ARGUMENT VALIDATION
# ==============================================================================

# Pipeline version; keep the Dockerfile labels in sync.
IDAT2VCF_VERSION='1.3.0'

# Display usage without requiring resources, mounted inputs, or logging access.
usage() {
    printf 'Usage: %s [options] <PROJECT_CODE>\n' "$0"
    printf '  --verbose       Stream pipeline events and tool output to the terminal.\n'
    printf '  --dry-run       Validate without converting; report every finding and a summary tally.\n'
    printf '  --force         Move an existing complete output set aside and replace it.\n'
    printf '  --recover       Move a partial output set (interrupted publication) aside.\n'
    printf '  --threads N     Parallelize supported bcftools stages (default: single).\n'
    printf '  --sample-map F  Rename VCF samples from a two-column TSV before publication.\n'
    printf '  --version       Print the pipeline version and exit.\n'
    printf 'By default, save the run log and print only the final success/failure status.\n'
    printf 'PROJECT_CODE must start with a letter or digit and contain only letters, digits, dot, underscore, or hyphen.\n'
}

# Validate arguments before creating files; keep the project code a safe basename.
VERBOSE=false
DRY_RUN=false
FORCE=false
RECOVER=false
PROJECT_CODE=''
SAMPLE_MAP_ARG=''
while (( $# > 0 )); do
    case "$1" in
        --verbose) VERBOSE=true ;;
        --dry-run) DRY_RUN=true ;;
        --force) FORCE=true ;;
        --recover) RECOVER=true ;;
        --threads)
            if [[ -z ${2:-} || ! $2 =~ ^(0|[1-9][0-9]*)$ ]]; then
                printf 'ERROR: --threads requires a non-negative integer: %s\n' "${2:-}" >&2
                usage >&2
                exit 1
            fi
            IDAT2VCF_THREADS=$2
            shift
            ;;
        --sample-map)
            if [[ -z ${2:-} ]]; then
                printf 'ERROR: --sample-map requires a file path\n' >&2
                usage >&2
                exit 1
            fi
            SAMPLE_MAP_ARG=$2
            shift
            ;;
        --version|-V) printf 'idat2vcf %s\n' "$IDAT2VCF_VERSION"; exit 0 ;;
        --help|-h) usage; exit 0 ;;
        --)
            shift
            if [[ $# != 1 || -n $PROJECT_CODE ]]; then
                usage >&2
                exit 1
            fi
            PROJECT_CODE=$1
            break
            ;;
        -*)
            printf 'ERROR: Unknown option: %s\n' "$1" >&2
            usage >&2
            exit 1
            ;;
        *)
            if [[ -n $PROJECT_CODE || -z $1 ]]; then
                usage >&2
                exit 1
            fi
            PROJECT_CODE=$1
            ;;
    esac
    shift
done
if [[ ! $PROJECT_CODE =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]; then
    usage >&2
    exit 1
fi

# Define data/log locations. Environment overrides support alternative mounts.
DATA_DIR=${DATA_DIR:-/data}
LOG_DIR=${LOG_DIR:-/container_logs}
IDAT2VCF_RESOURCES_DIR=${IDAT2VCF_RESOURCES_DIR:-/idat2vcf_resources}
IDAT_INPUT_DIR="${DATA_DIR}/idat_files"
# Use the exact manifest, cluster, and reference set verified during the build.
BPM_MANIFEST_FILE="${IDAT2VCF_RESOURCES_DIR}/GSA-24v3-0_A2.bpm"
CSV_MANIFEST_FILE="${IDAT2VCF_RESOURCES_DIR}/GSA-24v3-0_A2.csv"
EGT_CLUSTER_FILE="${IDAT2VCF_RESOURCES_DIR}/GSA-24v3-0_A1_ClusterFile.egt"
REFERENCE_GENOME="${IDAT2VCF_RESOURCES_DIR}/GCA_000001405.15_GRCh38_no_alt_analysis_set.fna"

# ==============================================================================
# LOGGING AND VALIDATION FUNCTIONS
# ==============================================================================

# Reject non-absolute HOST_LOG_DIR overrides before creating any files.
if [[ -n ${HOST_LOG_DIR:-} && $HOST_LOG_DIR != /* ]]; then
    printf 'FAILED: %s. HOST_LOG_DIR must be an absolute path: %s\n' \
        "$PROJECT_CODE" "$HOST_LOG_DIR" >&2
    exit 1
fi

# Validate the record-count guard inputs before any work is done, so a typo
# does not waste a full conversion run.
EXPECTED_RECORDS_COUNT=${EXPECTED_VCF_RECORDS:-653817}
# Require canonical decimal form: leading zeros would be reinterpreted as octal
# in the arithmetic comparison below.
if [[ ! $EXPECTED_RECORDS_COUNT =~ ^(0|[1-9][0-9]*)$ ]]; then
    printf 'FAILED: %s. EXPECTED_VCF_RECORDS must be a non-negative integer without leading zeros: %s\n' \
        "$PROJECT_CODE" "$EXPECTED_RECORDS_COUNT" >&2
    exit 1
fi

# Output files hold human genotype data and run logs may name sample aliases,
# so default to closing them to users outside the run's group. Callers may
# widen or narrow this with IDAT2VCF_UMASK.
IDAT2VCF_UMASK_VALUE=${IDAT2VCF_UMASK:-027}
if [[ ! $IDAT2VCF_UMASK_VALUE =~ ^[0-7]{3,4}$ ]]; then
    printf 'FAILED: %s. IDAT2VCF_UMASK must be an octal mode such as 027 or 0022: %s\n' \
        "$PROJECT_CODE" "$IDAT2VCF_UMASK_VALUE" >&2
    exit 1
fi
umask "$IDAT2VCF_UMASK_VALUE"
# Outputs hold human genotype data; flag umasks that leave them world-readable
# instead of failing, because the override is a documented setting.
umask_world_readable=false
if (( (8#$IDAT2VCF_UMASK_VALUE & 8#004) == 0 )); then
    umask_world_readable=true
fi

# Parallelize only the bcftools stages that support --threads; the conversion
# plugin and sort stage have no thread option, so 0 keeps every stage single.
IDAT2VCF_THREADS_VALUE=${IDAT2VCF_THREADS:-0}
if [[ ! $IDAT2VCF_THREADS_VALUE =~ ^(0|[1-9][0-9]*)$ ]]; then
    printf 'FAILED: %s. IDAT2VCF_THREADS must be a non-negative integer without leading zeros: %s\n' \
        "$PROJECT_CODE" "$IDAT2VCF_THREADS_VALUE" >&2
    exit 1
fi

# Redirect bcftools sort scratch files off the project mount when asked; a NAS
# mount would otherwise absorb them (see docs/usage.md).
if [[ -n ${SORT_TMPDIR:-} ]] && [[ ! -d $SORT_TMPDIR || ! -w $SORT_TMPDIR ]]; then
    printf 'FAILED: %s. SORT_TMPDIR must be an existing writable directory: %s\n' \
        "$PROJECT_CODE" "${SORT_TMPDIR:-}" >&2
    exit 1
fi

# Resolve the optional sample map before creating any files, so a mistyped
# path fails before a log or lock exists. Its contents are validated in the
# preflight below; here only existence and readability are checked, exactly
# like validate_file's criteria for the staged outputs.
if [[ -n $SAMPLE_MAP_ARG && ( ! -f $SAMPLE_MAP_ARG || ! -r $SAMPLE_MAP_ARG || ! -s $SAMPLE_MAP_ARG ) ]]; then
    printf 'FAILED: %s. --sample-map file missing, empty, or unreadable: %s\n' \
        "$PROJECT_CODE" "$SAMPLE_MAP_ARG" >&2
    exit 1
fi

# Create the directory before the first message and use a unique log per run.
if ! mkdir -p -- "$LOG_DIR"; then
    printf 'FAILED: %s. Cannot create log directory: %s\n' "$PROJECT_CODE" "$LOG_DIR" >&2
    exit 1
fi
if ! LOG_FILE=$(mktemp "${LOG_DIR}/${PROJECT_CODE}_$(date -u +%Y%m%dT%H%M%SZ)_XXXXXX.log"); then
    printf 'FAILED: %s. Cannot create a run log in: %s\n' "$PROJECT_CODE" "$LOG_DIR" >&2
    exit 1
fi
# mktemp creates owner-only files; widen the run log exactly as normal file
# creation would under the run's umask, so it stays readable to the same
# audience as the outputs it describes.
printf -v log_file_mode '%03o' $(( 8#666 & ~8#$IDAT2VCF_UMASK_VALUE ))
chmod "$log_file_mode" -- "$LOG_FILE" || :

# Show the host system log path in messages. An explicit HOST_LOG_DIR is the
# reliable override and the documented setting; otherwise this is a best-effort
# read of the bind-mount source in /proc/self/mountinfo. The mountinfo root is
# filesystem-relative and cannot be resolved for every mount layout, so
# unresolvable cases fall back to the container path.
LOG_HOST_DIR=${HOST_LOG_DIR:-}
if [[ -z $LOG_HOST_DIR ]]; then
    LOG_HOST_DIR=$(awk -v mount_point="$LOG_DIR" '$5 == mount_point {print $4; exit}' \
        /proc/self/mountinfo 2>/dev/null || true)
fi
# Collapse duplicate slashes for display; an override like '//host//logs//'
# would otherwise render as '//name.log'.
while [[ $LOG_HOST_DIR == *//* ]]; do
    LOG_HOST_DIR=${LOG_HOST_DIR//\/\//\/}
done
if [[ -z $LOG_HOST_DIR || $LOG_HOST_DIR == / ]]; then
    LOG_HOST_DIR=$LOG_DIR
fi
LOG_HOST_DIR=${LOG_HOST_DIR%/}
LOG_DISPLAY_PATH="${LOG_HOST_DIR}/${LOG_FILE##*/}"

# Preserve the original console streams for the final, unfiltered status summary.
# Quiet mode writes directly to the log; verbose mode also relays through tee.
exec {CONSOLE_OUT}>&1 {CONSOLE_ERR}>&2
LOG_CAPTURE_PID=''
if [[ $VERBOSE == true ]]; then
    exec > >(tee -a "$LOG_FILE" >&"$CONSOLE_OUT") 2>&1
    LOG_CAPTURE_PID=$!
else
    exec >>"$LOG_FILE" 2>&1
fi
LOGGER_READY=false

# Configure logshuru before sourcing. Shell capture owns the run log, so disable
# the logger's duplicate file sink. Raw bcftools diagnostics remain unfiltered.
export LOG_LEVEL=${LOG_LEVEL:-PROCESS}
export LOGSHURU_OUTPUT=${LOGSHURU_OUTPUT:-stderr}
export LOGSHURU_COLOR=${LOGSHURU_COLOR:-never}
export LOGSHURU_FORMAT=${LOGSHURU_FORMAT:-text}
export LOGSHURU_TZ=${LOGSHURU_TZ:-UTC}
export LOGSHURU_FILE=''
# Log a fatal error and exit through the cleanup handler.
# An ERROR event does not itself exit; logger failure must not prevent our exit.
fail() {
    log ERROR "$*" || :
    exit 1
}
# Require regular, readable, nonempty resource and output files.
validate_file() {
    [[ -f $1 && -r $1 && -s $1 ]] || fail "Required file missing, empty, or unreadable: $1"
}

# Move an existing complete or partial output set into a unique holding
# directory instead of failing, so --force/--recover reruns never destroy the
# replaced files and an interrupted publication stays inspectable.
move_outputs_aside() {
    local reason=$1 moved=0 file aside
    aside=$(mktemp -d "${DATA_DIR}/.${PROJECT_CODE}.idat2vcf.replaced.XXXXXX") \
        || fail "Cannot create holding directory in $DATA_DIR"
    for file in "$FINAL_VCF_FILE" "${FINAL_VCF_FILE}.csi" "$EXTRA_INFO_FILE" \
        "$QC_FILE" "$PUBLISH_MARKER"; do
        if [[ -e $file || -L $file ]]; then
            mv -- "$file" "$aside/" || fail "Cannot move file aside: $file"
            moved=$((moved + 1))
        fi
    done
    log WARNING "$reason: moved $moved file(s) to $aside" || :
    printf 'NOTE: %s: moved %s file(s) to %s. See: %s\n' \
        "$reason" "$moved" "$aside" "$LOG_DISPLAY_PATH" >&"$CONSOLE_ERR" || :
}

# ==============================================================================
# FAILURE HANDLING AND RUN-OWNED CLEANUP
# ==============================================================================

WORK_DIR=''
LOCK_DIR=''
# Remove only this run's intermediates on success; retain them for debugging on
# failure. Release only a project lock successfully acquired by this process.
cleanup() {
    local status=$?
    trap - EXIT ERR
    # A second INT/TERM arriving during cleanup would re-enter terminate_run
    # and exit mid-handler, leaking the lock and the retained intermediates;
    # ignore further signals so this handler always runs to completion.
    trap '' INT TERM
    if [[ -n $WORK_DIR && -d $WORK_DIR ]]; then
        if (( status == 0 )); then
            if ! rm -rf -- "$WORK_DIR"; then
                status=1
                log ERROR "Failed to clean working directory: $WORK_DIR" || :
            fi
        else
            log ERROR "Run failed (exit $status). Intermediates retained: $WORK_DIR" || :
        fi
    fi
    if [[ -n $LOCK_DIR ]]; then
        if ! rmdir -- "$LOCK_DIR"; then
            if (( status == 0 )); then
                status=1
            fi
            log ERROR "Failed to release project lock: $LOCK_DIR" || :
        fi
    fi

    # Close both pipe writers before waiting, so verbose output is fully drained
    # before the completion event and final summary. Capture failure must not
    # replace a tool error.
    exec 1>&"$CONSOLE_OUT" 2>&"$CONSOLE_ERR"
    if [[ -n $LOG_CAPTURE_PID ]]; then
        local capture_status=0
        wait "$LOG_CAPTURE_PID" || capture_status=$?
        if (( status == 0 && capture_status != 0 )); then
            status=$capture_status
        fi
    fi

    # Report completion only after working-directory cleanup, lock release, and
    # log draining. Initialization can fail before the logger is ready. The
    # formatted event goes only to the run log for every logger routing mode;
    # the console keeps one summary.
    if (( status == 0 )) && [[ $LOGGER_READY == true ]]; then
        log SUCCESS "Completed project: $PROJECT_CODE" >>"$LOG_FILE" 2>&1 || status=1
    fi

    if (( status == 0 )); then
        printf 'SUCCESS: %s completed. Log: %s\n' "$PROJECT_CODE" "$LOG_DISPLAY_PATH" || status=1
    else
        printf 'FAILED: %s (exit %s). Log: %s\n' "$PROJECT_CODE" "$status" "$LOG_DISPLAY_PATH" >&2 || :
    fi
    exit "$status"
}
# Preserve nonzero status and run cleanup after command failures or interruptions.
# Logging in traps is best-effort so logger failures cannot mask the original
# command status or prevent lock release and intermediate preservation.
trap cleanup EXIT
# Initialize only after installing the EXIT handler, so invalid configuration or
# a missing library produces a quiet-mode failure summary pointing to its log.
# Locate the pinned logger beside a checkout, or at its installed container path.
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
LOGGER_PATH="${SCRIPT_DIR}/lib/logshuru/logshuru.sh"
if [[ ! -r $LOGGER_PATH ]]; then
    LOGGER_PATH=/usr/local/share/idat2vcf/logshuru/logshuru.sh
fi
# shellcheck source=lib/logshuru/logshuru.sh
source "$LOGGER_PATH" || exit 1
LOGGER_READY=true
trap 'log ERROR "Command failed at line $LINENO (exit $?)" || :' ERR

# Dry-run check reporting on top of logshuru's report/report_summary layer:
# passing checks and findings become compact check records with a running
# tally, and the dry-run exit turns the failure tally into the run status.
# Real runs emit none of these records, so their log output is unchanged.
# Counting precedes threshold filtering: a record suppressed by LOG_LEVEL
# still counts toward the summary.
dry_report() {
    [[ $DRY_RUN == true ]] || return 0
    report "$@" || :
}

# Blocking findings fail fast in real runs; a dry run records the failure and
# continues so one validation pass surfaces every finding instead of stopping
# at the first one.
dry_fail() {
    if [[ $DRY_RUN == true ]]; then
        report fail "$*" || :
    else
        fail "$*"
    fi
}

# ==============================================================================
# INTERRUPTION HANDLING
# ==============================================================================

# docker stop sends SIGTERM only to the container init, which forwards it to
# this shell; the conversion pipeline children would otherwise keep running and
# force a timeout kill without any bookkeeping. Track the conversion as a
# background subshell so interruptions can terminate it promptly.
CONVERSION_PID=''

# List the direct child PIDs of a process without requiring pgrep/procps.
list_child_pids() {
    local children_file
    for children_file in /proc/"$1"/task/*/children; do
        [[ -r $children_file ]] || continue
        tr ' ' '\n' <"$children_file"
    done
}

# Report whether a process still runs and can hold resources open. A zombie is
# already dead for this purpose and no longer holds the capture pipe.
is_live_process() {
    local stat_line state
    stat_line=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
    # The comm field can contain spaces, so parse after the last ')'.
    state=${stat_line##*) }
    [[ $state != Z* ]]
}

# Terminate a process and all of its descendants, children first, so pipeline
# grandchildren stop before their parents exit.
terminate_tree() {
    local pid=$1 grandchild waited
    local -a grandchildren=()
    mapfile -t grandchildren < <(list_child_pids "$pid")
    for grandchild in "${grandchildren[@]}"; do
        [[ -n $grandchild ]] || continue
        terminate_tree "$grandchild"
    done
    kill -TERM "$pid" 2>/dev/null || :
    # Give SIGTERM a short window, then escalate to KILL so a tool that ignores
    # it cannot keep the capture pipe open and stall the EXIT handler's wait.
    for (( waited = 0; waited < 10; waited++ )); do
        is_live_process "$pid" || return 0
        sleep 0.1
    done
    kill -KILL "$pid" 2>/dev/null || :
}

# Terminate the conversion pipeline on INT/TERM, then let the EXIT handler
# retain intermediates, release the project lock, and print the final summary.
terminate_run() {
    local signal_status=$1 signal_message=$2
    # Ignore further signals once termination begins: a second INT/TERM would
    # otherwise kill this shell mid-termination, skipping the EXIT handler
    # and leaking the lock and intermediates.
    trap '' INT TERM
    trap - ERR
    log WARNING "$signal_message" || :
    if [[ -n $CONVERSION_PID ]]; then
        terminate_tree "$CONVERSION_PID"
    fi
    # Do not kill the tee capture here: the EXIT handler's cleanup closes the
    # pipe writers after the tool processes are gone, lets tee drain, and waits
    # for it. Killing tee first would make the later "Run failed" log write hit
    # a dead pipe and kill this shell by SIGPIPE mid-cleanup.
    exit "$signal_status"
}
trap 'terminate_run 130 "Interrupted"' INT
trap 'terminate_run 143 "Terminated"' TERM

# ==============================================================================
# FILE, DIRECTORY, AND PLUGIN VALIDATION
# ==============================================================================

log INFO "Starting project: $PROJECT_CODE; log: $LOG_DISPLAY_PATH"
if [[ $umask_world_readable == true ]]; then
    umask_note="IDAT2VCF_UMASK=$IDAT2VCF_UMASK_VALUE leaves outputs world-readable; prefer a group-only umask for genotype data"
    log WARNING "$umask_note" || :
    dry_report warn "$umask_note"
    printf 'NOTE: %s. See: %s\n' "$umask_note" "$LOG_DISPLAY_PATH" >&"$CONSOLE_ERR" || :
fi
log PROCESS 'Validating required files, directories, and plugins'
dry_report section 'Requirements'
# Gate flags keep a dry run away from probes whose prerequisite just failed:
# the probes are skipped and reported instead of failing again under strict
# mode. Real runs exit at the first blocking finding, so both flags are always
# true once their checks pass.
bcftools_available=true
idat_dir_readable=true
if command -v bcftools >/dev/null; then
    dry_report ok 'bcftools is on PATH'
else
    dry_fail 'bcftools is not on PATH'
    bcftools_available=false
fi
if [[ -d $DATA_DIR && -w $DATA_DIR ]]; then
    dry_report ok "data directory present and writable: $DATA_DIR"
else
    dry_fail "Data directory missing or unwritable: $DATA_DIR"
fi
if [[ -d $IDAT_INPUT_DIR && -r $IDAT_INPUT_DIR ]]; then
    dry_report ok "IDAT directory present and readable: $IDAT_INPUT_DIR"
else
    dry_fail "IDAT directory missing or unreadable: $IDAT_INPUT_DIR"
    idat_dir_readable=false
fi
dry_report section 'Resources'
# Per-file records let a dry run list several missing resources at once; a
# real run exits at the first bad file with the same message validate_file
# uses for the staged outputs below.
for file in "$BPM_MANIFEST_FILE" "$CSV_MANIFEST_FILE" "$EGT_CLUSTER_FILE" \
    "$REFERENCE_GENOME" "${REFERENCE_GENOME}.fai"; do
    if [[ -f $file && -r $file && -s $file ]]; then
        dry_report ok "resource file present and readable: ${file##*/}"
    else
        dry_fail "Required file missing, empty, or unreadable: $file"
    fi
done
# Build-time verification covers the default bundle. An overridden resources
# directory is verified against its own checksum manifest when one exists, so
# a mismatched reference/manifest pairing fails before any conversion work.
if [[ $IDAT2VCF_RESOURCES_DIR != /idat2vcf_resources && -f ${IDAT2VCF_RESOURCES_DIR}/resources.sha256 ]]; then
    log PROCESS "Verifying resource checksums in $IDAT2VCF_RESOURCES_DIR"
    if (cd -- "$IDAT2VCF_RESOURCES_DIR" && sha256sum --check --strict --quiet resources.sha256); then
        dry_report ok 'resource checksums verified against resources.sha256'
        log INFO "Resource checksums verified against resources.sha256"
    else
        dry_fail "Resource checksum verification failed in $IDAT2VCF_RESOURCES_DIR; see its resources.sha256"
    fi
fi
# Verify both plugins load before starting genotype conversion. The listing
# format varies across bcftools builds, so a missed line falls back to a
# direct load probe before declaring a plugin unavailable.
dry_report section 'Plugins'
if [[ $bcftools_available == true ]]; then
    plugins=$(bcftools plugin -l)
    for plugin in idat2gtc gtc2vcf; do
        if [[ $'\n'"$plugins"$'\n' == *$'\n'"$plugin"$'\n'* ]]; then
            dry_report ok "plugin available: $plugin"
            continue
        fi
        if bcftools +"$plugin" -h >/dev/null 2>&1; then
            dry_report warn "plugin $plugin was not listed by 'bcftools plugin -l' but loads directly"
            log WARNING "Plugin $plugin was not listed by 'bcftools plugin -l' but loads directly" || :
        else
            dry_fail "bcftools plugin unavailable: $plugin"
        fi
    done
    # Capture version information without printing the full copyright banner.
    bcftools_version=$(bcftools --version-only)
    log INFO "Using bcftools ${bcftools_version}"
else
    dry_report skip 'plugin availability not probed: bcftools is not on PATH'
fi

# ==============================================================================
# OUTPUT PROTECTION AND INPUT CHECKS
# ==============================================================================

# mkdir provides an atomic lock for cooperating runs sharing this output directory.
lock_path="${DATA_DIR}/.${PROJECT_CODE}.idat2vcf.lock"
dry_report section 'Outputs'
if mkdir -- "$lock_path"; then
    LOCK_DIR=$lock_path
    dry_report ok "project lock acquired: $lock_path"
else
    # LOCK_DIR stays unset on failure so cleanup never releases a lock this
    # run does not own; a real run has already exited through fail.
    dry_fail "Project lock exists or cannot be created: $lock_path"
fi
# Define the final output set and a publication marker: a run interrupted
# between the staged renames leaves a detectable partial set instead of one
# that silently blocks or mixes on the next run.
FINAL_VCF_FILE="${DATA_DIR}/${PROJECT_CODE}.vcf.gz"
EXTRA_INFO_FILE="${DATA_DIR}/${PROJECT_CODE}.extra.tsv"
QC_FILE="${DATA_DIR}/${PROJECT_CODE}.qc.json"
PUBLISH_MARKER="${DATA_DIR}/.${PROJECT_CODE}.idat2vcf.publishing"
existing_count=0
for file in "$FINAL_VCF_FILE" "${FINAL_VCF_FILE}.csi" "$EXTRA_INFO_FILE" "$QC_FILE"; do
    [[ -e $file || -L $file ]] && existing_count=$((existing_count + 1))
done
if [[ $DRY_RUN == true && $existing_count -gt 0 ]]; then
    if [[ $existing_count -eq 4 ]]; then
        dry_note="a complete output set for $PROJECT_CODE already exists; a real run would refuse without --force"
    else
        dry_note="a partial output set ($existing_count of 4 files) from an interrupted publication; a real run would fail without --recover"
    fi
    log WARNING "Dry run: $dry_note" || :
    dry_report warn "$dry_note"
    printf 'NOTE: Dry run: %s. See: %s\n' "$dry_note" "$LOG_DISPLAY_PATH" >&"$CONSOLE_ERR" || :
elif [[ $existing_count -gt 0 && $existing_count -lt 4 ]]; then
    if [[ $RECOVER == true ]]; then
        move_outputs_aside 'Recovering from an interrupted publication'
    else
        fail "Partial output set ($existing_count of 4 files) in $DATA_DIR from an interrupted publication; rerun with --recover or remove the remains manually"
    fi
elif [[ $existing_count -eq 4 ]]; then
    if [[ $FORCE == true ]]; then
        move_outputs_aside 'Replacing the existing output set (--force)'
    else
        for file in "$FINAL_VCF_FILE" "${FINAL_VCF_FILE}.csi" "$EXTRA_INFO_FILE" "$QC_FILE"; do
            [[ ! -e $file && ! -L $file ]] || fail "Refusing to replace existing output: $file"
        done
    fi
fi
[[ $existing_count -eq 0 ]] && dry_report ok "no existing outputs conflict with ${PROJECT_CODE}.*"
if [[ -e $PUBLISH_MARKER || -L $PUBLISH_MARKER ]]; then
    if [[ $DRY_RUN == true ]]; then
        marker_note="a stale publication marker from an interrupted earlier run is present; a real run would remove it"
        log WARNING "Dry run: $marker_note: $PUBLISH_MARKER" || :
        dry_report warn "$marker_note"
        printf 'NOTE: Dry run: %s. See: %s\n' "$marker_note" "$LOG_DISPLAY_PATH" >&"$CONSOLE_ERR" || :
    else
        log WARNING "Removing a stale publication marker from an interrupted earlier run: $PUBLISH_MARKER" || :
        rm -f -- "$PUBLISH_MARKER" || fail "Cannot remove stale publication marker: $PUBLISH_MARKER"
    fi
fi
[[ ! -e $PUBLISH_MARKER && ! -L $PUBLISH_MARKER ]] && dry_report ok 'no stale publication marker'

# Preflight: fail fast unless every top-level *_Grn.idat has a same-directory
# matching *_Red.idat and the counts agree, so mistakes surface before
# genotyping starts. The search is top-level only because the upstream plugin
# does not recurse into subdirectories. -xtype f follows symlinks to regular
# files, so symlinked IDAT pairs count like the files they reference.
# A dry run whose input directory is missing or unreadable records that
# finding once and skips the find-based probes instead of failing them all;
# a real run never reaches this code with an unreadable directory.
dry_report section 'Inputs'
grn_count=0
red_count=0
idat_count=0
pairing_failures=0
if [[ $idat_dir_readable == true ]]; then
    grn_count=$(find "$IDAT_INPUT_DIR" -maxdepth 1 -xtype f -name '*_Grn.idat' -printf '. ' | wc -w)
    red_count=$(find "$IDAT_INPUT_DIR" -maxdepth 1 -xtype f -name '*_Red.idat' -printf '. ' | wc -w)
    (( grn_count > 0 )) || dry_fail "No *_Grn.idat files found in $IDAT_INPUT_DIR"
    (( grn_count == red_count )) || \
        dry_fail "Unpaired IDAT files: $grn_count _Grn vs $red_count _Red in $IDAT_INPUT_DIR"
    while IFS= read -r grn_file; do
        red_file=${grn_file%_Grn.idat}_Red.idat
        if [[ -f $red_file ]]; then
            :
        else
            dry_fail "Missing matching Red IDAT for: $grn_file"
            pairing_failures=$((pairing_failures + 1))
        fi
    done < <(find "$IDAT_INPUT_DIR" -maxdepth 1 -xtype f -name '*_Grn.idat')
    if (( grn_count > 0 && grn_count == red_count && pairing_failures == 0 )); then
        dry_report ok "every _Grn.idat has a matching _Red.idat: $grn_count pair(s)"
    fi
    idat_count=$(find "$IDAT_INPUT_DIR" -maxdepth 1 -xtype f -name '*.idat' -printf '. ' | wc -w)
else
    dry_report skip 'IDAT pairing not probed: IDAT directory is missing or unreadable'
fi
if (( idat_count != grn_count + red_count )); then
    naming_note="$((idat_count - grn_count - red_count)) .idat file(s) do not follow the _Grn/_Red naming and are ignored"
    log WARNING "$naming_note" || :
    dry_report warn "$naming_note"
    printf 'NOTE: %s. See: %s\n' "$naming_note" "$LOG_DISPLAY_PATH" >&"$CONSOLE_ERR" || :
fi
broken_link_count=0
if [[ $idat_dir_readable == true ]]; then
    broken_link_count=$(find "$IDAT_INPUT_DIR" -maxdepth 1 -xtype l -printf '. ' | wc -w)
fi
if (( broken_link_count > 0 )); then
    broken_note="$broken_link_count broken symlink(s) in $IDAT_INPUT_DIR are ignored"
    log WARNING "$broken_note" || :
    dry_report warn "$broken_note"
    printf 'NOTE: %s. See: %s\n' "$broken_note" "$LOG_DISPLAY_PATH" >&"$CONSOLE_ERR" || :
fi

# Optional sample renaming: --sample-map maps each filename-derived sample ID
# to an output sample name applied before publication (see docs/usage.md).
# Structure, duplicate names, and coverage of every input sample are validated
# here so a dry run reports every finding in one pass; the conversion stage
# re-checks the intersection against the actual VCF sample list. Entries that
# match no input sample are ignored with a warning, so one cohort map can
# serve projects that convert only a subset of its IDATs.
declare -A SAMPLE_MAP
declare -A SAMPLE_MAP_TARGETS
sample_map_missing_list=''
sample_map_missing_count=0
sample_map_extra_list=''
sample_map_extra_count=0
map_entry_count=0
if [[ -n $SAMPLE_MAP_ARG ]]; then
    dry_report section 'Sample map'
    map_bad_count=0
    map_bad_first=''
    map_dupe_source=''
    map_dupe_target=''
    map_line_no=0
    while IFS= read -r map_line || [[ -n $map_line ]]; do
        map_line_no=$((map_line_no + 1))
        # Skip blank lines and # comments; mapping sheets often carry notes.
        [[ -z $map_line || $map_line == \#* ]] && continue
        IFS=$'\t' read -r map_old map_new map_rest <<<"$map_line"
        if [[ -z $map_old || -z $map_new || -n ${map_rest:-} ]]; then
            map_bad_count=$((map_bad_count + 1))
            [[ -n $map_bad_first ]] || \
                map_bad_first="line $map_line_no: expected two tab-separated nonempty columns"
            continue
        fi
        # Target names become VCF header sample columns, so they follow the
        # same safe-charset rule as the project code (no whitespace, which the
        # VCF header format forbids).
        if [[ ! $map_new =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]; then
            map_bad_count=$((map_bad_count + 1))
            [[ -n $map_bad_first ]] || \
                map_bad_first="line $map_line_no: target name must start with a letter or digit and contain only letters, digits, dot, underscore, or hyphen"
            continue
        fi
        if [[ -n ${SAMPLE_MAP[$map_old]+set} ]]; then
            [[ -n $map_dupe_source ]] || \
                map_dupe_source="line $map_line_no: duplicate sample ID '$map_old'"
            continue
        fi
        if [[ -n ${SAMPLE_MAP_TARGETS[$map_new]+set} ]]; then
            [[ -n $map_dupe_target ]] || \
                map_dupe_target="line $map_line_no: target name '$map_new' is already mapped from '${SAMPLE_MAP_TARGETS[$map_new]}'"
            continue
        fi
        SAMPLE_MAP[$map_old]=$map_new
        SAMPLE_MAP_TARGETS[$map_new]=$map_old
        map_entry_count=$((map_entry_count + 1))
    done <"$SAMPLE_MAP_ARG"
    if (( map_bad_count > 0 )); then
        dry_fail "Sample map has $map_bad_count invalid line(s); first $map_bad_first"
    fi
    [[ -z $map_dupe_source ]] || dry_fail "Sample map maps a sample ID more than once; first $map_dupe_source"
    [[ -z $map_dupe_target ]] || dry_fail "Sample map reuses a target name; first $map_dupe_target"
    if [[ $idat_dir_readable == true ]]; then
        # Filename-derived sample IDs, exactly as the upstream plugin derives
        # them: the basename of each top-level *_Grn.idat without its channel
        # suffix. Coverage is strict: every input sample must be mapped.
        declare -A INPUT_SAMPLE_IDS
        while IFS= read -r grn_name; do
            map_sample_id=${grn_name##*/}
            map_sample_id=${map_sample_id%_Grn.idat}
            INPUT_SAMPLE_IDS[$map_sample_id]=1
            if [[ -z ${SAMPLE_MAP[$map_sample_id]+set} ]]; then
                sample_map_missing_count=$((sample_map_missing_count + 1))
                sample_map_missing_list="$sample_map_missing_list'$map_sample_id' "
            fi
        done < <(find "$IDAT_INPUT_DIR" -maxdepth 1 -xtype f -name '*_Grn.idat')
        if (( sample_map_missing_count > 0 )); then
            dry_fail "No mapping for $sample_map_missing_count input sample(s): $sample_map_missing_list"
        else
            dry_report ok "every input sample has a mapping in the sample map: $grn_count sample(s)"
        fi
        if (( map_entry_count > 0 )); then
            for map_key in "${!SAMPLE_MAP[@]}"; do
                if [[ -z ${INPUT_SAMPLE_IDS[$map_key]+set} ]]; then
                    sample_map_extra_count=$((sample_map_extra_count + 1))
                    sample_map_extra_list="$sample_map_extra_list'$map_key' "
                fi
            done
            if (( sample_map_extra_count > 0 )); then
                map_extra_note="$sample_map_extra_count unused sample map entries are ignored (no matching input sample): $sample_map_extra_list"
                log WARNING "$map_extra_note" || :
                dry_report warn "$map_extra_note"
                printf 'NOTE: %s. See: %s\n' "$map_extra_note" "$LOG_DISPLAY_PATH" >&"$CONSOLE_ERR" || :
            fi
        fi
    else
        dry_report skip 'sample map coverage not probed: IDAT directory is missing or unreadable'
    fi
fi

# Optional integrity gate: a project-supplied checksum manifest is verified
# before any conversion work, mirroring the resource bundle's manifest.
INPUT_CHECKSUMS_FILE="${IDAT_INPUT_DIR}/idat_checksums.sha256"
if [[ -f $INPUT_CHECKSUMS_FILE ]]; then
    log PROCESS "Verifying IDAT checksums against $INPUT_CHECKSUMS_FILE"
    if (cd -- "$IDAT_INPUT_DIR" && sha256sum --check --quiet idat_checksums.sha256); then
        dry_report ok 'IDAT checksums verified against idat_checksums.sha256'
        log INFO "IDAT checksums verified against idat_checksums.sha256"
    else
        dry_fail "IDAT checksum verification failed; see $INPUT_CHECKSUMS_FILE"
    fi
fi
log INFO "Found $grn_count paired IDAT samples ($((grn_count + red_count)) files)"

# A dry run stops here: arguments, directories, resources, plugins, the lock,
# pairing, and any existing outputs have been validated without converting,
# and every finding is already on record. The summary tally is the exit
# decision: any failed check (or a failed summary write) fails the dry run,
# while warning-only findings pass, matching the earlier NOTE semantics.
if [[ $DRY_RUN == true ]]; then
    if report_summary "$PROJECT_CODE preflight"; then
        log SUCCESS "Dry run complete: $grn_count paired IDAT sample(s) and all resources validated for $PROJECT_CODE"
        exit 0
    fi
    exit 1
fi

# ==============================================================================
# IDAT TO GTC CONVERSION
# ==============================================================================

# Isolate each run so pre-existing GTC files cannot enter the conversion or cleanup.
WORK_DIR=$(mktemp -d "${DATA_DIR}/.${PROJECT_CODE}.idat2vcf.XXXXXX")
GTC_OUTPUT_DIR="${WORK_DIR}/gtc_files"
mkdir -- "$GTC_OUTPUT_DIR"

# Run both conversion stages, staged validation, and publication in a background
# subshell. wait() in the parent lets the INT/TERM handlers above terminate the
# whole pipeline promptly while preserving this run's bookkeeping.
run_conversion() {
    # The parent reports this subshell's failure once through wait; an
    # inherited ERR trap would log every command failure twice.
    trap - ERR
    log DEBUG "Working directory: $WORK_DIR"
    log PROCESS 'Starting IDAT to GTC conversion'
    bcftools +idat2gtc \
        --bpm "$BPM_MANIFEST_FILE" \
        --egt "$EGT_CLUSTER_FILE" \
        --idats "$IDAT_INPUT_DIR" \
        --output "$GTC_OUTPUT_DIR"
    # Verify that genotyping produced exactly one GTC per IDAT pair: a
    # partially successful batch would otherwise silently drop samples.
    gtc_count=$(find "$GTC_OUTPUT_DIR" -type f -name '*.gtc' -printf '. ' | wc -w)
    (( gtc_count > 0 )) || fail 'No GTC files generated'
    (( gtc_count == grn_count )) || \
        fail "Generated $gtc_count GTC files but $grn_count IDAT pair(s) were provided"
    log INFO "Generated $gtc_count GTC files"

    # Stage results in the working directory; publish them only after validation.
    STAGED_VCF="${WORK_DIR}/${PROJECT_CODE}.vcf.gz"
    STAGED_EXTRA="${WORK_DIR}/${PROJECT_CODE}.extra.tsv"
    STAGED_QC="${WORK_DIR}/${PROJECT_CODE}.qc.json"
    # Stream uncompressed BCF between stages to avoid intermediate serialization.
    # norm -c x excludes reference-mismatching records; --write-index creates the CSI.
    # Sorting writes scratch files under SORT_TMPDIR when set, keeping them off
    # slow project mounts; only norm supports --threads among these stages.
    sort_scratch_prefix="${WORK_DIR}/sort.XXXXXX"
    if [[ -n ${SORT_TMPDIR:-} ]]; then
        sort_scratch_prefix="${SORT_TMPDIR}/sort.XXXXXX"
    fi
    norm_threads_args=()
    if (( IDAT2VCF_THREADS_VALUE > 0 )); then
        norm_threads_args=(--threads "$IDAT2VCF_THREADS_VALUE")
    fi
    log PROCESS 'Starting GTC to VCF conversion, sorting, and normalization'
    bcftools +gtc2vcf \
        --no-version -Ou \
        --bpm "$BPM_MANIFEST_FILE" \
        --csv "$CSV_MANIFEST_FILE" \
        --egt "$EGT_CLUSTER_FILE" \
        --gtcs "$GTC_OUTPUT_DIR" \
        --fasta-ref "$REFERENCE_GENOME" \
        --extra "$STAGED_EXTRA" |
        bcftools sort -Ou -T "$sort_scratch_prefix" |
        bcftools norm --no-version -Oz -c x -f "$REFERENCE_GENOME" \
            "${norm_threads_args[@]+"${norm_threads_args[@]}"}" \
            -o "$STAGED_VCF" --write-index

    # Check all expected artifacts, VCF header readability, and index readability.
    for file in "$STAGED_VCF" "${STAGED_VCF}.csi" "$STAGED_EXTRA"; do
        validate_file "$file"
    done
    bcftools view -h "$STAGED_VCF" >/dev/null
    # The published artifact: renamed through --sample-map below, otherwise the
    # sort/norm stage output unchanged.
    PUBLICATION_VCF="$STAGED_VCF"
    PUBLICATION_CSI="${STAGED_VCF}.csi"
    samples_renamed=0
    if [[ -n $SAMPLE_MAP_ARG ]]; then
        log PROCESS "Renaming samples with the sample map: $SAMPLE_MAP_ARG"
        # Intersect the validated map with the actual VCF sample list. The
        # preflight checked coverage against filename-derived IDs; this
        # re-check catches any naming surprise from the conversion itself.
        staged_map="${WORK_DIR}/sample_map.tsv"
        : >"$staged_map"
        while IFS= read -r vcf_sample; do
            [[ -n $vcf_sample ]] || continue
            map_target=${SAMPLE_MAP[$vcf_sample]:-}
            [[ -n $map_target ]] || \
                fail "VCF sample '$vcf_sample' has no mapping in $SAMPLE_MAP_ARG"
            printf '%s\t%s\n' "$vcf_sample" "$map_target" >>"$staged_map"
            samples_renamed=$((samples_renamed + 1))
        done < <(bcftools query -l "$STAGED_VCF")
        (( samples_renamed > 0 )) || fail 'No samples to rename in the VCF'
        # reheader rewrites only the header, so the index is regenerated and
        # every guard below validates the exact artifact that will publish.
        STAGED_VCF_RENAMED="${WORK_DIR}/${PROJECT_CODE}.renamed.vcf.gz"
        bcftools reheader -s "$staged_map" -o "$STAGED_VCF_RENAMED" "$STAGED_VCF"
        bcftools index -c -f "$STAGED_VCF_RENAMED"
        validate_file "$STAGED_VCF_RENAMED"
        validate_file "${STAGED_VCF_RENAMED}.csi"
        # Exact-result guard: the renamed header must carry the requested
        # sample names and nothing else.
        diff <(bcftools query -l "$STAGED_VCF_RENAMED" | sort) \
            <(cut -f2 "$staged_map" | sort) >/dev/null || \
            fail "Renaming did not produce the requested sample names: $STAGED_VCF_RENAMED"
        # Keep .extra.tsv consistent with the VCF: rename its sample_name
        # column with the same map. The gtc column keeps the original
        # filename-derived identifier as provenance.
        awk -F '\t' -v OFS='\t' -v map_file="$staged_map" '
            BEGIN { while ((getline map_line < map_file) > 0) { split(map_line, map_pair, "\t"); map[map_pair[1]] = map_pair[2] } }
            NR == 1 { for (i = 1; i <= NF; i++) if ($i == "sample_name") col = i; print; next }
            { if (!col || !($(col) in map)) unmapped++; else $(col) = map[$(col)]; print }
            END { exit (unmapped) ? 1 : 0 }
        ' "$STAGED_EXTRA" >"${STAGED_EXTRA}.renamed" || \
            fail "Cannot rename sample_name in $STAGED_EXTRA: a data row has no mapping or the header lacks the column"
        mv -- "${STAGED_EXTRA}.renamed" "$STAGED_EXTRA"
        validate_file "$STAGED_EXTRA"
        log INFO "Renamed $samples_renamed sample(s) with the sample map"
        PUBLICATION_VCF="$STAGED_VCF_RENAMED"
        PUBLICATION_CSI="${STAGED_VCF_RENAMED}.csi"
    fi
    # Guard against a VCF that quietly lost samples: the header must carry one
    # sample per input IDAT pair, like the GTC count check above.
    sample_count=$(bcftools query -l "$PUBLICATION_VCF" | wc -l)
    (( sample_count == grn_count )) || \
        fail "VCF contains $sample_count sample(s) but $grn_count IDAT pair(s) were provided"
    log INFO "VCF carries $sample_count sample(s), matching the input pairs"
    # Capture the indexed record count instead of printing a bare number, and
    # require canonical decimal form: leading zeros would be reinterpreted as
    # octal in the comparison below.
    indexed_records=$(bcftools index -n "$PUBLICATION_VCF")
    [[ $indexed_records =~ ^(0|[1-9][0-9]*)$ ]] || \
        fail "Unexpected record count output from 'bcftools index -n': '$indexed_records'"
    log DEBUG "Indexed records: $indexed_records"
    # Guard against a silently wrong reference/manifest pairing: the validated
    # count for this exact bundle is 653,817. A deviation is flagged on the
    # console as well as in the log (it would otherwise be invisible in quiet
    # mode); with EXPECTED_VCF_RECORDS_STRICT set it fails the run before
    # publication with the dedicated status 65 (EX_DATAERR), so calling
    # scripts can distinguish a count mismatch from a crash.
    record_count_matches=true
    if (( indexed_records != EXPECTED_RECORDS_COUNT )); then
        record_count_matches=false
        deviation_note="Indexed record count $indexed_records differs from the validated count $EXPECTED_RECORDS_COUNT; verify the reference/manifest pairing"
        log WARNING "$deviation_note; see this log for details" || :
        printf 'NOTE: %s. See: %s\n' "$deviation_note" "$LOG_DISPLAY_PATH" >&"$CONSOLE_ERR" || :
        if [[ -n ${EXPECTED_VCF_RECORDS_STRICT:-} ]]; then
            log ERROR "$deviation_note (EXPECTED_VCF_RECORDS_STRICT is set)" || :
            exit 65
        fi
    fi
    # Machine-readable QC summary next to the outputs, built only from values
    # already validated above. When a sample map was applied, record its
    # basename (JSON-escaped) and the number of renamed samples.
    qc_map_fields=''
    if [[ -n $SAMPLE_MAP_ARG ]]; then
        qc_map_basename=${SAMPLE_MAP_ARG##*/}
        qc_map_basename=${qc_map_basename//\\/\\\\}
        qc_map_basename=${qc_map_basename//\"/\\\"}
        qc_map_fields=",\"sample_map\":\"$qc_map_basename\",\"samples_renamed\":$samples_renamed"
    fi
    printf '{"project":"%s","status":"success","bcftools_version":"%s","samples_expected":%s,"samples_in_vcf":%s,"gtc_files":%s,"indexed_records":%s,"expected_records":%s,"record_count_matches":%s%s,"completed":"%s"}\n' \
        "$PROJECT_CODE" "$bcftools_version" "$grn_count" "$sample_count" "$gtc_count" \
        "$indexed_records" "$EXPECTED_RECORDS_COUNT" "$record_count_matches" \
        "$qc_map_fields" \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$STAGED_QC"
    validate_file "$STAGED_QC"
    # Publish only validated files, while holding the lock. The marker makes
    # an interruption between renames detectable as a partial set; the index
    # and metadata land before the primary VCF so consumers keying on the VCF
    # find its companions already in place.
    printf 'idat2vcf publication for %s started %s\n' \
        "$PROJECT_CODE" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$PUBLISH_MARKER"
    mv -- "$STAGED_EXTRA" "$EXTRA_INFO_FILE"
    mv -- "$PUBLICATION_CSI" "${FINAL_VCF_FILE}.csi"
    mv -- "$PUBLICATION_VCF" "$FINAL_VCF_FILE"
    mv -- "$STAGED_QC" "$QC_FILE"
    if ! rm -f -- "$PUBLISH_MARKER"; then
        log ERROR "Failed to remove publication marker; remove it before the next run: $PUBLISH_MARKER" || :
    fi
    log INFO "Outputs: $FINAL_VCF_FILE; ${FINAL_VCF_FILE}.csi; $EXTRA_INFO_FILE; $QC_FILE"
}
run_conversion &
CONVERSION_PID=$!
wait "$CONVERSION_PID"
# The EXIT handler cleans up, logs completion, and prints the final console status.
