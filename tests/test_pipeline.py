"""Standard-library orchestration checks using a fake bcftools executable."""

import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="idat2vcf-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.inputs = self.data / "idat_files"
        self.inputs.mkdir(parents=True)
        for channel in ("Grn", "Red"):
            (self.inputs / f"sample_{channel}.idat").write_text("test input\n")
        self.logs = self.root / "logs"
        resources = self.root / "resources"
        resources.mkdir()
        for line in (ROOT / "resources.sha256").read_text().splitlines():
            (resources / line.split()[1]).write_text("test resource\n")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        tool = bin_dir / "bcftools"
        shutil.copyfile(ROOT / "tests/fixtures/bcftools", tool)
        tool.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "DATA_DIR": str(self.data),
            "LOG_DIR": str(self.logs),
            "IDAT2VCF_RESOURCES_DIR": str(resources),
            "MOCK_FAIL": "",
            "MOCK_LOG_FAILURE_FLAG": "",
            "MOCK_STAGE_SLEEP": "",
            "HOST_LOG_DIR": "",
            "EXPECTED_VCF_RECORDS": "1",
            "IDAT2VCF_THREADS": "",
            "SORT_TMPDIR": "",
            "MOCK_GTC_COUNT": "",
            "MOCK_SAMPLE_COUNT": "",
            "MOCK_INDEX_OUTPUT": "",
            "MOCK_PLUGIN_LISTING": "",
            "MOCK_IGNORE_TERM": "",
            "LOG_LEVEL": "PROCESS",
            "LOGSHURU_OUTPUT": "stderr",
            "LOGSHURU_FORMAT": "text",
            "LOGSHURU_COLOR": "never",
            "LOGSHURU_TZ": "UTC",
        }
        self.host_tee = shutil.which("tee")
        self.host_date = shutil.which("date")

    def run_pipeline(self, *args):
        return subprocess.run(
            ["bash", str(ROOT / "idat2vcf.docker.sh"), *args],
            env=self.env, capture_output=True, text=True, timeout=15,
        )

    def assert_unlocked(self):
        self.assertFalse((self.data / ".PROJECT.idat2vcf.lock").exists())

    def latest_log_text(self):
        latest = max(self.logs.glob("*.log"), key=lambda p: p.stat().st_mtime)
        return latest.read_text()

    def test_success_and_repeated_run_protection(self):
        unrelated = self.data / "gtc_files"
        unrelated.mkdir()
        sentinel = unrelated / "existing.gtc"
        sentinel.write_text("keep")
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertTrue(result.stdout.startswith(f"SUCCESS: PROJECT completed. Log: {self.logs}/"))
        self.assertEqual(result.stderr, "")
        self.assertNotIn("bcftools test double", result.stdout)
        for suffix in ("vcf.gz", "vcf.gz.csi", "extra.tsv"):
            self.assertTrue((self.data / f"PROJECT.{suffix}").is_file())
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertEqual(list(self.data.glob(".PROJECT.idat2vcf.*")), [])
        self.assertEqual(len(list(self.logs.glob("*.log"))), 1)
        log_text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("| PROCESS", log_text)
        self.assertIn("| SUCCESS", log_text)
        self.assertRegex(log_text, r"idat2vcf\.docker\.sh:cleanup:\d+ - Completed project")
        self.assertEqual(log_text.count("Completed project: PROJECT"), 1)
        self.assertNotIn("\x1b[", log_text)
        self.assertIn("Using bcftools 1.0-test", log_text)
        self.assertNotIn("Copyright (C)", log_text)
        self.assertNotIn("NO WARRANTY", log_text)
        self.assertNotRegex(log_text, r"(?m)^1$")
        previous = (self.data / "PROJECT.vcf.gz").read_bytes()
        repeated = self.run_pipeline("PROJECT")
        self.assertNotEqual(repeated.returncode, 0)
        self.assertTrue(repeated.stderr.startswith("FAILED: PROJECT (exit 1). Log: "))
        self.assertEqual(repeated.stdout, "")
        self.assertIn("Refusing to replace", "".join(p.read_text() for p in self.logs.glob("*.log")))
        self.assertEqual((self.data / "PROJECT.vcf.gz").read_bytes(), previous)
        self.assert_unlocked()

    def test_each_conversion_failure_is_logged_and_preserved(self):
        for stage in ("+idat2gtc", "+gtc2vcf", "sort", "norm"):
            with self.subTest(stage=stage):
                self.env["MOCK_FAIL"] = stage
                result = self.run_pipeline("PROJECT")
                self.assertEqual(result.returncode, 42, result.stdout + result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(len(result.stderr.splitlines()), 1)
                self.assertIn("FAILED: PROJECT (exit 42). Log:", result.stderr)
                logs = "".join(p.read_text() for p in self.logs.glob("*.log"))
                self.assertIn(f"Injected failure: {stage}", logs)
                self.assertIn("Intermediates retained:", logs)
                self.assertFalse((self.data / "PROJECT.vcf.gz").exists())
                self.assert_unlocked()
        self.assertEqual(len(list(self.data.glob(".PROJECT.idat2vcf.*"))), 4)

    def test_verbose_flag_streams_and_drains_before_final_summary(self):
        for args in (("--verbose", "PROJECT_A"), ("PROJECT_B", "--verbose")):
            with self.subTest(args=args):
                result = self.run_pipeline(*args)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertIn("| PROCESS", result.stdout)
                self.assertNotIn("| SUCCESS", result.stdout)
                self.assertNotIn("Completed project:", result.stdout)
                self.assertNotIn("Copyright (C)", result.stdout)
                self.assertNotRegex(result.stdout, r"(?m)^1$")
                self.assertTrue(result.stdout.splitlines()[-1].startswith("SUCCESS: "))
                self.assertEqual(list(self.data.glob(".*.idat2vcf.*")), [])

    def test_debug_details_and_no_console_banner(self):
        self.env["LOG_LEVEL"] = "DEBUG"
        result = self.run_pipeline("--verbose", "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Indexed records: 1", text)
        self.assertIn("Working directory:", text)
        self.assertIn("Using bcftools 1.0-test", text)
        self.assertIn("fake idat2gtc progress", text)
        self.assertNotIn("Copyright (C)", text)
        self.assertNotIn("Copyright (C)", result.stdout)
        self.assertNotRegex(result.stdout, r"(?m)^1$")
        self.assertTrue(result.stdout.splitlines()[-1].startswith("SUCCESS: "))

    def test_verbose_failure_keeps_tool_output_and_returns_original_status(self):
        self.env["MOCK_FAIL"] = "+idat2gtc"
        result = self.run_pipeline("--verbose", "PROJECT")
        self.assertEqual(result.returncode, 42)
        self.assertIn("Injected failure: +idat2gtc", result.stdout)
        self.assertIn("Intermediates retained:", result.stdout)
        self.assertIn("FAILED: PROJECT (exit 42). Log:", result.stderr)
        self.assertNotIn("SUCCESS: PROJECT", result.stdout)
        self.assert_unlocked()

    def test_cleanup_failure_cannot_report_success(self):
        rmdir = self.root / "bin/rmdir"
        rmdir.write_text("#!/usr/bin/env bash\nexit 74\n")
        rmdir.chmod(0o755)
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("FAILED: PROJECT", result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Failed to release project lock", text)
        self.assertNotIn("| SUCCESS", text)
        self.assertTrue((self.data / ".PROJECT.idat2vcf.lock").exists())

    def test_host_log_dir_override_shows_system_path(self):
        for override in ("/host/system/logs/", "/host/system/my logs/"):
            with self.subTest(override=override):
                for suffix in ("vcf.gz", "vcf.gz.csi", "extra.tsv", "qc.json"):
                    path = self.data / f"PROJECT.{suffix}"
                    if path.exists():
                        path.unlink()
                self.env["HOST_LOG_DIR"] = override
                result = self.run_pipeline("PROJECT")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                expected_prefix = override.rstrip("/")
                self.assertRegex(
                    result.stdout,
                    r"(?m)^SUCCESS: PROJECT completed\. Log: " + re.escape(expected_prefix)
                    + r"/PROJECT_\S+\.log$",
                )
                text = max(self.logs.glob("*.log"), key=lambda p: p.stat().st_mtime).read_text()
                self.assertIn(f"log: {expected_prefix}/", text)
                self.assertNotIn("log: " + expected_prefix + "//", text)

    def test_invalid_host_log_dir_rejected_before_side_effects(self):
        self.env["HOST_LOG_DIR"] = "relative/logs"
        result = self.run_pipeline("PROJECT")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HOST_LOG_DIR must be an absolute path", result.stderr)
        self.assertFalse(self.logs.exists())

    def test_completion_event_reaches_log_for_all_logger_routing_modes(self):
        for mode in ("stderr", "stdout", "split"):
            with self.subTest(mode=mode):
                self.env["LOGSHURU_OUTPUT"] = mode
                result = self.run_pipeline("PROJECT")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                text = next(self.logs.glob("*.log")).read_text()
                self.assertEqual(text.count("Completed project: PROJECT"), 1)
                self.assertEqual(text.count("| SUCCESS"), 1)
                self.assertEqual(len(result.stdout.splitlines()), 1)
                self.assertTrue(result.stdout.startswith("SUCCESS: PROJECT completed."))
                for suffix in ("vcf.gz", "vcf.gz.csi", "extra.tsv", "qc.json"):
                    (self.data / f"PROJECT.{suffix}").unlink()

    def test_termination_prompts_cleanup_and_kills_pipeline(self):
        self.env["MOCK_STAGE_SLEEP"] = "8"
        process = subprocess.Popen(
            ["bash", str(ROOT / "idat2vcf.docker.sh"), "PROJECT"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(1.5)
        # Mirror docker stop semantics: SIGTERM reaches only the main process.
        # Time the kill from the signal, not from process start, so a slow
        # startup on a loaded machine cannot produce a false failure.
        sent = time.monotonic()
        process.terminate()
        out, err = process.communicate(timeout=30)
        elapsed = time.monotonic() - sent
        self.assertLess(elapsed, 6, "Termination did not interrupt the pipeline promptly")
        self.assertEqual(process.returncode, 143, out + err)
        self.assertTrue(err.startswith("FAILED: PROJECT (exit 143). Log: "), err)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("| WARNING", text)
        self.assertIn("Terminated", text)
        self.assertIn("Intermediates retained:", text)
        self.assert_unlocked()
        self.assertFalse((self.data / "PROJECT.vcf.gz").exists())
        self.assertEqual(len(list(self.data.glob(".PROJECT.idat2vcf.*"))), 1)

    def test_verbose_termination_prompts_cleanup_and_kills_pipeline(self):
        self.env["MOCK_STAGE_SLEEP"] = "8"
        process = subprocess.Popen(
            ["bash", str(ROOT / "idat2vcf.docker.sh"), "--verbose", "PROJECT"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(1.5)
        # docker stop/SIGTERM must also be safe during a verbose run: cleanup
        # runs with the tee capture still alive, prints FAILED, and unlocks.
        sent = time.monotonic()
        process.terminate()
        out, err = process.communicate(timeout=30)
        elapsed = time.monotonic() - sent
        self.assertLess(elapsed, 6, "Termination did not interrupt the pipeline promptly")
        self.assertEqual(process.returncode, 143, out + err)
        self.assertTrue(err.startswith("FAILED: PROJECT (exit 143). Log: "), err)
        self.assertIn("| PROCESS", out)  # verbose output streamed before the kill
        self.assertIn("Intermediates retained:", out)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("| WARNING", text)
        self.assertIn("Terminated", text)
        self.assertIn("Intermediates retained:", text)
        self.assert_unlocked()
        self.assertFalse((self.data / "PROJECT.vcf.gz").exists())
        self.assertEqual(len(list(self.data.glob(".PROJECT.idat2vcf.*"))), 1)

    def test_sigint_exits_130_with_cleanup(self):
        self.env["MOCK_STAGE_SLEEP"] = "8"
        process = subprocess.Popen(
            ["bash", str(ROOT / "idat2vcf.docker.sh"), "PROJECT"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(1.5)
        sent = time.monotonic()
        process.send_signal(signal.SIGINT)
        out, err = process.communicate(timeout=30)
        elapsed = time.monotonic() - sent
        self.assertLess(elapsed, 6, "Interrupt did not stop the pipeline promptly")
        self.assertEqual(process.returncode, 130, out + err)
        self.assertTrue(err.startswith("FAILED: PROJECT (exit 130). Log: "), err)
        self.assert_unlocked()
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Interrupted", text)

    def install_failing_tee(self):
        tee = self.root / "bin/tee"
        tee.write_text(f'#!/usr/bin/env bash\n{self.host_tee} "$@"\nexit 7\n')
        tee.chmod(0o755)

    def test_cleanup_failure_does_not_mask_tool_error(self):
        self.env["MOCK_FAIL"] = "+idat2gtc"
        rmdir = self.root / "bin/rmdir"
        rmdir.write_text("#!/usr/bin/env bash\nexit 74\n")
        rmdir.chmod(0o755)
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 42)
        self.assertIn("FAILED: PROJECT (exit 42). Log:", result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Failed to release project lock", text)
        self.assertIn("Intermediates retained:", text)
        self.assertNotIn("| SUCCESS", text)

    def test_capture_failure_cannot_report_success(self):
        self.install_failing_tee()
        result = self.run_pipeline("--verbose", "PROJECT")
        self.assertEqual(result.returncode, 7)
        self.assertIn("FAILED: PROJECT (exit 7). Log:", result.stderr)
        self.assertNotIn("SUCCESS: PROJECT completed.", result.stdout)
        self.assert_unlocked()

    def test_capture_failure_does_not_mask_tool_error(self):
        self.install_failing_tee()
        self.env["MOCK_FAIL"] = "+idat2gtc"
        result = self.run_pipeline("--verbose", "PROJECT")
        self.assertEqual(result.returncode, 42)
        self.assertIn("FAILED: PROJECT (exit 42). Log:", result.stderr)
        self.assert_unlocked()

    def test_filtered_events_do_not_interrupt_conversion(self):
        self.env["LOG_LEVEL"] = "ERROR"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertNotIn("| PROCESS", text)
        self.assertNotIn("Completed project:", text)
        self.assertIn("fake idat2gtc progress", text)  # Raw tool output stays captured.
        self.assertTrue(result.stdout.startswith("SUCCESS: PROJECT completed."))
        self.assert_unlocked()

    def test_json_events_keep_context_and_do_not_duplicate_file_sink(self):
        self.env["LOGSHURU_FORMAT"] = "json"
        other_sink = self.root / "unexpected.log"
        self.env["LOGSHURU_FILE"] = str(other_sink)
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = next(self.logs.glob("*.log")).read_text().splitlines()
        events = [json.loads(line) for line in lines if line.startswith("{")]
        completed = [event for event in events if event["message"] == "Completed project: PROJECT"]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["level"], "SUCCESS")
        self.assertEqual(completed[0]["function"], "cleanup")
        self.assertGreater(completed[0]["line"], 0)
        self.assertFalse(other_sink.exists())

    def test_logger_failure_preserves_tool_exit_and_cleanup(self):
        self.env["MOCK_FAIL"] = "+idat2gtc"
        self.env["MOCK_LOG_FAILURE_FLAG"] = str(self.root / "logger-failure")
        date = self.root / "bin/date"
        date.write_text(
            '#!/usr/bin/env bash\n'
            f'if [[ -f "$MOCK_LOG_FAILURE_FLAG" ]]; then exit 73; fi\n'
            f'exec {self.host_date} "$@"\n'
        )
        date.chmod(0o755)
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 42, result.stdout + result.stderr)
        self.assertIn("FAILED: PROJECT (exit 42). Log:", result.stderr)
        self.assert_unlocked()
        self.assertEqual(len(list(self.data.glob(".PROJECT.idat2vcf.*"))), 1)
        self.assertFalse((self.data / "PROJECT.vcf.gz").exists())

    def test_invalid_logger_configuration_fails_before_acquiring_lock(self):
        self.env["LOG_LEVEL"] = "INVALID"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("FAILED: PROJECT (exit 1). Log:", result.stderr)
        self.assertIn("Invalid LOG_LEVEL", next(self.logs.glob("*.log")).read_text())
        self.assert_unlocked()

    def test_invalid_arguments_have_no_side_effects(self):
        for args in ((), ("../unsafe",), ("-bad",), ("a", "b"), ("", "PROJECT"),
                     ("--verbose",), ("--unknown", "PROJECT")):
            with self.subTest(args=args):
                self.assertNotEqual(self.run_pipeline(*args).returncode, 0)
        self.assertFalse(self.logs.exists())
        self.assertEqual(self.run_pipeline("--help").returncode, 0)
        help_result = self.run_pipeline("--verbose", "--help")
        self.assertEqual(help_result.returncode, 0)
        self.assertIn("--verbose", help_result.stdout)
        self.assertFalse(self.logs.exists())

    def test_existing_lock_is_preserved(self):
        lock = self.data / ".PROJECT.idat2vcf.lock"
        lock.mkdir()
        result = self.run_pipeline("PROJECT")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(lock.is_dir())
        self.assertIn("Project lock", next(self.logs.glob("*.log")).read_text())
        self.assertIn("FAILED: PROJECT", result.stderr)

    def test_missing_resource(self):
        resource = Path(self.env["IDAT2VCF_RESOURCES_DIR"]) / "GSA-24v3-0_A2.bpm"
        resource.unlink()
        result = self.run_pipeline("PROJECT")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Required file missing", next(self.logs.glob("*.log")).read_text())
        self.assertIn("FAILED: PROJECT", result.stderr)
        self.assert_unlocked()

    def test_empty_inputs_release_lock(self):
        for path in self.inputs.iterdir():
            path.unlink()
        result = self.run_pipeline("PROJECT")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No *_Grn.idat files", next(self.logs.glob("*.log")).read_text())
        self.assertIn("FAILED: PROJECT", result.stderr)
        self.assert_unlocked()

    def test_unpaired_idats_fail_before_conversion(self):
        (self.inputs / "sample_Red.idat").unlink()
        result = self.run_pipeline("PROJECT")
        self.assertNotEqual(result.returncode, 0)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Unpaired IDAT files: 1 _Grn vs 0 _Red", text)
        self.assertIn("FAILED: PROJECT", result.stderr)
        self.assert_unlocked()
        self.assertEqual(list(self.data.glob(".PROJECT.idat2vcf.*")), [])

    def test_mismatched_names_with_equal_counts_fail_before_conversion(self):
        (self.inputs / "sample_Red.idat").rename(self.inputs / "other_Red.idat")
        result = self.run_pipeline("PROJECT")
        self.assertNotEqual(result.returncode, 0)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Missing matching Red IDAT for:", text)
        self.assertIn("sample_Grn.idat", text)
        self.assert_unlocked()

    def test_extra_nonstandard_idat_files_warn_but_convert(self):
        (self.inputs / "legacy.idat").write_text("test input\n")
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("1 .idat file(s) do not follow the _Grn/_Red naming", text)
        self.assertIn("| WARNING", text)
        self.assertIn("Found 1 paired IDAT samples (2 files)", text)
        self.assert_unlocked()

    def test_record_count_deviation_warns_without_failing(self):
        self.env["EXPECTED_VCF_RECORDS"] = "2"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn(
            "Indexed record count 1 differs from the validated count 2", text
        )
        self.assertIn("| WARNING", text)
        self.assertTrue(result.stdout.startswith("SUCCESS: PROJECT completed."))
        # The deviation must be visible in quiet mode, not only in the log.
        self.assertTrue(
            result.stderr.startswith(
                "NOTE: Indexed record count 1 differs from the validated count 2;"
            ),
            result.stderr,
        )
        self.assertTrue(result.stderr.endswith(".log\n"))
        self.assert_unlocked()

    def test_record_count_deviation_strict_mode_fails_before_publication(self):
        self.env["EXPECTED_VCF_RECORDS"] = "2"
        self.env["EXPECTED_VCF_RECORDS_STRICT"] = "1"
        result = self.run_pipeline("PROJECT")
        # 65 = EX_DATAERR, distinguishing a count mismatch from other failures.
        self.assertEqual(result.returncode, 65, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("FAILED: PROJECT (exit 65). Log:", result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("differs from the validated count 2", text)
        self.assertIn("EXPECTED_VCF_RECORDS_STRICT is set", text)
        self.assertFalse((self.data / "PROJECT.vcf.gz").exists())
        self.assert_unlocked()

    def test_invalid_expected_record_count_rejected_at_startup(self):
        self.env["EXPECTED_VCF_RECORDS"] = "many"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("must be a non-negative integer", result.stderr)
        # Rejected before any work: no log directory is created.
        self.assertFalse(self.logs.exists())

    def test_leading_zero_record_counts_rejected_at_startup(self):
        # "09" would be an invalid octal and "010" the octal value 8 in the
        # arithmetic record-count comparison, so both are rejected up front.
        for value in ("09", "010"):
            with self.subTest(value=value):
                self.env["EXPECTED_VCF_RECORDS"] = value
                result = self.run_pipeline("PROJECT")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("without leading zeros", result.stderr)
                self.assertFalse(self.logs.exists())

    def test_nested_idat_files_fail_preflight_like_the_plugin(self):
        nested = self.inputs / "sub"
        nested.mkdir()
        for channel in ("Grn", "Red"):
            shutil.copyfile(self.inputs / f"sample_{channel}.idat", nested / f"sample_{channel}.idat")
        for path in self.inputs.glob("*.idat"):
            path.unlink()
        result = self.run_pipeline("PROJECT")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "No *_Grn.idat files found", next(self.logs.glob("*.log")).read_text()
        )
        self.assert_unlocked()

    def test_run_log_and_outputs_match_default_umask(self):
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # The default umask 027 keeps group access for colleagues and closes
        # access to other users, because outputs hold human genotype data.
        for path in (
            next(self.logs.glob("*.log")),
            self.data / "PROJECT.vcf.gz",
            self.data / "PROJECT.vcf.gz.csi",
            self.data / "PROJECT.extra.tsv",
        ):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640, path.name)

    def test_idat2vcf_umask_override_widens_or_narrows_outputs(self):
        latest_log = lambda: max(
            self.logs.glob("*.log"), key=lambda p: p.stat().st_mtime
        )
        for override, expected in (("022", 0o644), ("0022", 0o644), ("077", 0o600)):
            with self.subTest(override=override):
                for path in self.data.glob("PROJECT.*"):
                    path.unlink()
                self.env["IDAT2VCF_UMASK"] = override
                result = self.run_pipeline("PROJECT")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                for path in (
                    latest_log(),
                    self.data / "PROJECT.vcf.gz",
                    self.data / "PROJECT.vcf.gz.csi",
                    self.data / "PROJECT.extra.tsv",
                ):
                    self.assertEqual(
                        stat.S_IMODE(path.stat().st_mode), expected, path.name
                    )

    def test_invalid_idat2vcf_umask_rejected_at_startup(self):
        for value in ("abc", "8", "0x", "12", "-27"):
            with self.subTest(value=value):
                self.env["IDAT2VCF_UMASK"] = value
                result = self.run_pipeline("PROJECT")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("must be an octal mode", result.stderr)
                # Rejected before any work: no log directory is created.
                self.assertFalse(self.logs.exists())

    def test_version_flag_prints_version_without_side_effects(self):
        result = self.run_pipeline("--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "idat2vcf 1.3.0\n")
        self.assertEqual(result.stderr, "")
        self.assertEqual(list(self.data.glob("PROJECT.*")), [])
        self.assertFalse(self.logs.exists())

    def test_gtc_count_must_match_idat_pairs(self):
        for channel in ("Grn", "Red"):
            (self.inputs / f"second_{channel}.idat").write_text("test input\n")
        self.env["MOCK_GTC_COUNT"] = "1"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Generated 1 GTC files but 2 IDAT pair(s) were provided", text)
        self.assertFalse((self.data / "PROJECT.vcf.gz").exists())
        self.assert_unlocked()

    def test_index_count_output_is_validated(self):
        for value in ("not-a-number", "007", "-1"):
            with self.subTest(value=value):
                for path in self.data.glob("PROJECT.*"):
                    path.unlink()
                self.env["MOCK_INDEX_OUTPUT"] = value
                result = self.run_pipeline("PROJECT")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                text = self.latest_log_text()
                self.assertIn("Unexpected record count output from 'bcftools index -n'", text)
                self.assertFalse((self.data / "PROJECT.vcf.gz").exists())
                self.assert_unlocked()

    def test_vcf_sample_count_must_match_idat_pairs(self):
        for channel in ("Grn", "Red"):
            (self.inputs / f"second_{channel}.idat").write_text("test input\n")
        self.env["MOCK_GTC_COUNT"] = "2"
        self.env["MOCK_SAMPLE_COUNT"] = "1"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("VCF contains 1 sample(s) but 2 IDAT pair(s) were provided", text)
        self.assertFalse((self.data / "PROJECT.vcf.gz").exists())
        self.assert_unlocked()

    def test_second_signal_does_not_leak_lock(self):
        self.env["MOCK_STAGE_SLEEP"] = "8"
        self.env["MOCK_IGNORE_TERM"] = "1"
        process = subprocess.Popen(
            ["bash", str(ROOT / "idat2vcf.docker.sh"), "PROJECT"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(1.5)
        process.terminate()
        # A second SIGTERM lands while termination/cleanup is still running;
        # it must be ignored instead of killing the shell mid-cleanup.
        time.sleep(0.3)
        process.terminate()
        out, err = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 143, out + err)
        self.assertTrue(err.startswith("FAILED: PROJECT (exit 143). Log: "), err)
        self.assertEqual(err.count("FAILED: PROJECT"), 1)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertEqual(text.count("Terminated"), 1)
        self.assertIn("Intermediates retained:", text)
        self.assert_unlocked()

    def test_tool_failure_is_reported_once(self):
        self.env["MOCK_FAIL"] = "+idat2gtc"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 42, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        # The inherited ERR trap used to log every failure twice: once inside
        # the conversion subshell and once from wait in the parent.
        self.assertEqual(text.count("Command failed at line"), 1)

    def test_symlinked_idat_pairs_are_converted(self):
        real = self.root / "idat_store"
        real.mkdir()
        for channel in ("Grn", "Red"):
            (self.inputs / f"sample_{channel}.idat").rename(real / f"sample_{channel}.idat")
            (self.inputs / f"sample_{channel}.idat").symlink_to(
                real / f"sample_{channel}.idat"
            )
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.data / "PROJECT.vcf.gz").is_file())
        self.assert_unlocked()

    def test_broken_idat_symlinks_are_ignored_with_warning(self):
        (self.inputs / "dangling_Grn.idat").symlink_to(self.root / "missing.idat")
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("1 broken symlink(s)", text)
        self.assertIn("Found 1 paired IDAT samples (2 files)", text)
        self.assert_unlocked()

    def test_partial_output_set_requires_recover(self):
        (self.data / "PROJECT.vcf.gz").write_text("partial remains\n")
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        text = self.latest_log_text()
        self.assertIn("Partial output set (1 of 4 files)", text)
        self.assertIn("--recover", text)
        self.assert_unlocked()

        result = self.run_pipeline("--recover", "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        aside = list(self.data.glob(".PROJECT.idat2vcf.replaced.*"))
        self.assertEqual(len(aside), 1)
        self.assertTrue((aside[0] / "PROJECT.vcf.gz").is_file())
        self.assertIn("Recovering from an interrupted publication", result.stderr)
        self.assertTrue((self.data / "PROJECT.vcf.gz").is_file())
        self.assert_unlocked()

    def test_force_replaces_complete_output_set(self):
        first = self.run_pipeline("PROJECT")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        original = (self.data / "PROJECT.vcf.gz").read_bytes()
        result = self.run_pipeline("--force", "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        aside = list(self.data.glob(".PROJECT.idat2vcf.replaced.*"))
        self.assertEqual(len(aside), 1)
        self.assertEqual((aside[0] / "PROJECT.vcf.gz").read_bytes(), original)
        self.assertEqual(len(list(aside[0].glob("PROJECT.*"))), 4)
        self.assertIn("Replacing the existing output set (--force)", result.stderr)
        self.assert_unlocked()

    def test_dry_run_validates_without_converting(self):
        result = self.run_pipeline("--dry-run", "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith("SUCCESS: PROJECT completed."))
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Dry run complete: 1 paired IDAT sample(s)", text)
        self.assertIn("== Requirements ==", text)
        self.assertIn("[ OK ] every _Grn.idat has a matching _Red.idat: 1 pair(s)", text)
        self.assertRegex(
            text, r"PROJECT preflight: \d+ ok, \d+ warnings, 0 failed; fixes applied: 0, skipped: 0"
        )
        self.assertEqual(list(self.data.glob("PROJECT.*")), [])
        self.assert_unlocked()

        # Existing outputs are reported as a finding, not a dry-run failure.
        for suffix in ("vcf.gz", "vcf.gz.csi", "extra.tsv", "qc.json"):
            (self.data / f"PROJECT.{suffix}").write_text("existing\n")
        result = self.run_pipeline("--dry-run", "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(
            result.stderr.startswith(
                "NOTE: Dry run: a complete output set for PROJECT already exists;"
            ),
            result.stderr,
        )
        self.assertIn(
            "[WARN] a complete output set for PROJECT already exists", self.latest_log_text()
        )

    def test_dry_run_reports_every_finding_in_one_pass(self):
        # Two independent blocking findings: a missing resource file and an
        # unpaired IDAT. A real run fails fast at the first one (the resource
        # file, checked earlier); a dry run records all of them plus the
        # per-file pairing failure, and the summary tally fails the run.
        (self.root / "resources" / "GCA_000001405.15_GRCh38_no_alt_analysis_set.fna.fai").unlink()
        (self.inputs / "sample_Red.idat").unlink()

        result = self.run_pipeline("--dry-run", "PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(result.stderr.startswith("FAILED: PROJECT (exit 1). Log: "))
        text = self.latest_log_text()
        self.assertIn(
            "[FAIL] Required file missing, empty, or unreadable: "
            f"{self.root / 'resources' / 'GCA_000001405.15_GRCh38_no_alt_analysis_set.fna.fai'}",
            text,
        )
        self.assertIn("[FAIL] Unpaired IDAT files: 1 _Grn vs 0 _Red", text)
        self.assertIn(f"[FAIL] Missing matching Red IDAT for: {self.inputs / 'sample_Grn.idat'}", text)
        self.assertRegex(
            text, r"PROJECT preflight: \d+ ok, \d+ warnings, 3 failed; fixes applied: 0, skipped: 0"
        )
        self.assert_unlocked()

        # The same project still fails fast on a real run: only the first
        # finding is logged before the exit.
        real = self.run_pipeline("PROJECT")
        self.assertEqual(real.returncode, 1, real.stdout + real.stderr)
        real_text = self.latest_log_text()
        self.assertIn("Required file missing, empty, or unreadable", real_text)
        self.assertNotIn("Unpaired IDAT files", real_text)

    def test_threads_and_sort_tmpdir_options(self):
        scratch = self.root / "scratch"
        scratch.mkdir()
        self.env["SORT_TMPDIR"] = str(scratch)
        result = self.run_pipeline("--threads", "2", "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_unlocked()

        self.env["SORT_TMPDIR"] = str(self.root / "missing-dir")
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1)
        self.assertIn("SORT_TMPDIR must be an existing writable directory", result.stderr)

        self.env["SORT_TMPDIR"] = ""
        result = self.run_pipeline("--threads", "fast", "PROJECT")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--threads requires a non-negative integer", result.stderr)

    def test_qc_json_reports_run_summary(self):
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        qc = json.loads((self.data / "PROJECT.qc.json").read_text())
        self.assertEqual(qc["project"], "PROJECT")
        self.assertEqual(qc["status"], "success")
        self.assertEqual(qc["bcftools_version"], "1.0-test")
        self.assertEqual(qc["samples_expected"], 1)
        self.assertEqual(qc["samples_in_vcf"], 1)
        self.assertEqual(qc["gtc_files"], 1)
        self.assertEqual(qc["indexed_records"], 1)
        self.assertEqual(qc["expected_records"], 1)
        self.assertIs(qc["record_count_matches"], True)
        self.assertRegex(qc["completed"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        # The map fields appear only when a sample map is applied.
        self.assertNotIn("sample_map", qc)
        self.assertNotIn("samples_renamed", qc)

    def test_sample_map_renames_samples_before_publication(self):
        map_path = self.data / "sample_map.tsv"
        map_path.write_text("sample\tPT-001\n")
        result = self.run_pipeline("--sample-map", str(map_path), "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # The fake reheader records the applied mapping in the published VCF.
        self.assertEqual((self.data / "PROJECT.vcf.gz").read_text(), "sample\tPT-001\n")
        self.assertTrue((self.data / "PROJECT.vcf.gz.csi").is_file())
        # The extra.tsv header locates sample_name; the gtc column keeps the
        # original filename-derived identifier and only sample_name changes.
        extra_lines = (self.data / "PROJECT.extra.tsv").read_text().splitlines()
        self.assertEqual(extra_lines[0].split("\t")[4], "sample_name")
        self.assertEqual(extra_lines[1].split("\t")[0], "sample.gtc")
        self.assertEqual(extra_lines[1].split("\t")[4], "PT-001")
        qc = json.loads((self.data / "PROJECT.qc.json").read_text())
        self.assertEqual(qc["sample_map"], "sample_map.tsv")
        self.assertEqual(qc["samples_renamed"], 1)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("Renaming samples with the sample map", text)
        self.assertIn("Renamed 1 sample(s) with the sample map", text)
        self.assert_unlocked()

        # A rerun still refuses to replace the renamed set.
        previous = (self.data / "PROJECT.vcf.gz").read_bytes()
        repeated = self.run_pipeline("--sample-map", str(map_path), "PROJECT")
        self.assertNotEqual(repeated.returncode, 0)
        self.assertEqual((self.data / "PROJECT.vcf.gz").read_bytes(), previous)
        self.assert_unlocked()

    def test_sample_map_missing_file_fails_before_any_files(self):
        result = self.run_pipeline("--sample-map", str(self.data / "no-map.tsv"), "PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertTrue(
            result.stderr.startswith(
                "FAILED: PROJECT. --sample-map file missing, empty, or unreadable:"
            ),
            result.stderr,
        )
        self.assertFalse(self.logs.exists())
        self.assertEqual(list(self.data.glob("PROJECT.*")), [])

        result = self.run_pipeline("--sample-map")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--sample-map requires a file path", result.stderr)

    def test_sample_map_failures_are_rejected_before_conversion(self):
        cases = {
            "one column": ("sample\n", "expected two tab-separated nonempty columns"),
            "three columns": ("sample\tPT-001\textra\n",
                              "expected two tab-separated nonempty columns"),
            "invalid target": ("sample\tbad name!\n",
                               "target name must start with a letter or digit"),
            "duplicate source": ("sample\tPT-001\nsample\tPT-002\n",
                                 "duplicate sample ID 'sample'"),
            "duplicate target": ("sample\tPT-001\nother\tPT-001\n",
                                 "target name 'PT-001' is already mapped from"),
            "unmapped input sample": ("other\tX-1\n",
                                      "No mapping for 1 input sample(s): 'sample'"),
        }
        for name, (content, message) in cases.items():
            with self.subTest(case=name):
                map_path = self.root / "map.tsv"
                map_path.write_text(content)
                result = self.run_pipeline("--sample-map", str(map_path), "PROJECT")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(list(self.data.glob("PROJECT.*")), [])
                self.assertEqual(list(self.data.glob(".PROJECT.idat2vcf.*")), [])
                self.assert_unlocked()
                text = self.latest_log_text()
                self.assertIn(message, text)
                # Rejected during preflight: no conversion stage ever ran.
                self.assertNotIn("Renaming samples with the sample map", text)

    def test_sample_map_extra_entries_warn_but_convert(self):
        map_path = self.data / "cohort_map.tsv"
        map_path.write_text("sample\tPT-001\nother_sample\tX-1\n")
        result = self.run_pipeline("--sample-map", str(map_path), "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(
            result.stderr.startswith("NOTE: 1 unused sample map entries are ignored"),
            result.stderr,
        )
        text = self.latest_log_text()
        self.assertIn(
            "1 unused sample map entries are ignored (no matching input sample): 'other_sample'",
            text,
        )
        self.assertEqual((self.data / "PROJECT.vcf.gz").read_text(), "sample\tPT-001\n")
        qc = json.loads((self.data / "PROJECT.qc.json").read_text())
        self.assertEqual(qc["samples_renamed"], 1)
        self.assert_unlocked()

    def test_sample_map_dry_run_reports_findings_in_one_pass(self):
        # A valid map: coverage is reported as a passing check and the dry
        # run passes without converting.
        map_path = self.data / "sample_map.tsv"
        map_path.write_text("sample\tPT-001\n")
        result = self.run_pipeline("--dry-run", "--sample-map", str(map_path), "PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = next(self.logs.glob("*.log")).read_text()
        self.assertIn("== Sample map ==", text)
        self.assertIn(
            "[ OK ] every input sample has a mapping in the sample map: 1 sample(s)", text
        )
        self.assertEqual(list(self.data.glob("PROJECT.*")), [])
        self.assert_unlocked()

        # An invalid map: duplicate-ID, duplicate-target, and coverage
        # findings are all recorded in one pass and the tally fails the run.
        # 'ghost' maps first and duplicates itself; 'other' reuses ghost's
        # target; the only input sample 'sample' is never mapped.
        bad_map = self.data / "bad_map.tsv"
        bad_map.write_text("ghost\tPT-001\nghost\tPT-002\nother\tPT-001\n")
        result = self.run_pipeline("--dry-run", "--sample-map", str(bad_map), "PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        text = self.latest_log_text()
        self.assertIn("[FAIL] Sample map maps a sample ID more than once", text)
        self.assertIn("[FAIL] Sample map reuses a target name", text)
        self.assertIn("[FAIL] No mapping for 1 input sample(s): 'sample'", text)
        self.assertIn(
            "[WARN] 1 unused sample map entries are ignored (no matching input sample): 'ghost'",
            text,
        )
        self.assertRegex(text, r"PROJECT preflight: \d+ ok, \d+ warnings, 3 failed")

    def test_sample_map_reheader_failure_fails_and_preserves(self):
        map_path = self.data / "sample_map.tsv"
        map_path.write_text("sample\tPT-001\n")
        self.env["MOCK_FAIL"] = "reheader"
        result = self.run_pipeline("--sample-map", str(map_path), "PROJECT")
        self.assertEqual(result.returncode, 42, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("FAILED: PROJECT (exit 42)", result.stderr)
        logs = "".join(p.read_text() for p in self.logs.glob("*.log"))
        self.assertIn("Injected failure: reheader", logs)
        self.assertIn("Intermediates retained:", logs)
        self.assertFalse((self.data / "PROJECT.vcf.gz").exists())
        self.assert_unlocked()


    def test_world_readable_umask_emits_warning(self):
        self.env["IDAT2VCF_UMASK"] = "000"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(
            result.stderr.startswith("NOTE: IDAT2VCF_UMASK=000 leaves outputs world-readable"),
            result.stderr,
        )
        self.assertEqual(
            stat.S_IMODE((self.data / "PROJECT.vcf.gz").stat().st_mode), 0o666
        )

        for path in self.data.glob("PROJECT.*"):
            path.unlink()
        self.env["IDAT2VCF_UMASK"] = "077"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")

    def test_resource_override_with_manifest_is_verified(self):
        import hashlib

        resources = Path(self.env["IDAT2VCF_RESOURCES_DIR"])
        lines = []
        for path in sorted(resources.iterdir()):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            lines.append(f"{digest}  {path.name}")
        (resources / "resources.sha256").write_text("\n".join(lines) + "\n")

        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.latest_log_text()
        self.assertIn("Resource checksums verified against resources.sha256", text)

        for path in self.data.glob("PROJECT.*"):
            path.unlink()
        (resources / "GSA-24v3-0_A2.bpm").write_text("tampered\n")
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        text = self.latest_log_text()
        self.assertIn("Resource checksum verification failed", text)
        self.assert_unlocked()

    def test_input_checksum_manifest_is_verified(self):
        import hashlib

        lines = []
        for channel in ("Grn", "Red"):
            path = self.inputs / f"sample_{channel}.idat"
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            lines.append(f"{digest}  sample_{channel}.idat")
        (self.inputs / "idat_checksums.sha256").write_text("\n".join(lines) + "\n")

        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.latest_log_text()
        self.assertIn("IDAT checksums verified against idat_checksums.sha256", text)

        for path in self.data.glob("PROJECT.*"):
            path.unlink()
        (self.inputs / "sample_Grn.idat").write_text("tampered input\n")
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        text = self.latest_log_text()
        self.assertIn("IDAT checksum verification failed", text)
        self.assert_unlocked()

    def test_plugin_listing_fallback_probe(self):
        self.env["MOCK_PLUGIN_LISTING"] = "idat2gtc"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.latest_log_text()
        self.assertIn("Plugin gtc2vcf was not listed by 'bcftools plugin -l' but loads directly", text)

        for path in self.data.glob("PROJECT.*"):
            path.unlink()
        self.env["MOCK_PLUGIN_LISTING"] = "nothing"
        self.env["MOCK_FAIL"] = "+idat2gtc"
        result = self.run_pipeline("PROJECT")
        self.assertNotEqual(result.returncode, 0)
        text = self.latest_log_text()
        self.assertIn("bcftools plugin unavailable: idat2gtc", text)
        self.assert_unlocked()

    def test_host_log_dir_duplicate_slashes_are_collapsed(self):
        self.env["HOST_LOG_DIR"] = "//host//system//logs//"
        result = self.run_pipeline("PROJECT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(
            result.stdout,
            r"(?m)^SUCCESS: PROJECT completed\. Log: /host/system/logs/PROJECT_\S+\.log$",
        )


if __name__ == "__main__":
    unittest.main()
