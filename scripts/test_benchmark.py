"""Supervisor checks using short-lived dummy processes, not the user's services."""
import os
import io
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from benchmark import failure_tail, host_snapshot, monitor, native_leaks, ports, register_table, stop, write_postgres_resources


class HostTelemetryTests(unittest.TestCase):
    def test_linux_counters_preserve_iowait_steal_and_memory_units(self):
        values = {"/proc/stat": "cpu 10 0 20 30 4 5 6 7 0 0\ncpu0 1 2 3\n",
                  "/proc/meminfo": "MemTotal: 16000 kB\nMemAvailable: 8000 kB\nSwapTotal: 4000 kB\nSwapFree: 3000 kB\nSecret: 999 kB\n"}
        with patch("benchmark.Path.read_text", autospec=True, side_effect=lambda path: values[str(path)]), \
             patch("benchmark.os.getloadavg", return_value=(1, 2, 3)), \
             patch("benchmark.os.cpu_count", return_value=4):
            result = host_snapshot()
        self.assertEqual(result["cpu_count"], 4)
        self.assertEqual(result["cpu_ticks"]["iowait"], 4)
        self.assertEqual(result["cpu_ticks"]["steal"], 7)
        self.assertEqual(result["memory_kib"], dict(MemTotal=16000, MemAvailable=8000, SwapTotal=4000, SwapFree=3000))
        self.assertEqual(result["load_average"], [1, 2, 3])

    def test_unavailable_host_telemetry_is_optional(self):
        with patch("benchmark.Path.read_text", side_effect=OSError), \
             patch("benchmark.os.getloadavg", side_effect=OSError):
            result = host_snapshot()
        self.assertIn("time_unix", result)
        self.assertNotIn("cpu_ticks", result)
        self.assertNotIn("memory_kib", result)
        self.assertNotIn("load_average", result)

    def test_cpu_diagnostics_keep_exit_status_and_are_sampled_without_extra_ps(self):
        for cpu in ("12.5", "unavailable", "nan"):
            with self.subTest(cpu=cpu), tempfile.TemporaryDirectory() as folder:
                server = MagicMock(pid=123)
                server.poll.return_value = None
                child = MagicMock(pid=456)
                child.poll.side_effect = [None, None, None, 0, 0]
                child.wait.return_value = 7
                with patch("benchmark.subprocess.Popen", return_value=child), \
                     patch("benchmark.subprocess.run", return_value=subprocess.CompletedProcess(["ps"], 0, "1024 " + cpu, "")) as ps, \
                     patch("benchmark.host_snapshot", return_value={"cpu_count": 4}) as host, \
                     patch("benchmark.time.monotonic", side_effect=[0, .1, .2, .8, .9, 2.2, 2.3, 2.4]), \
                     patch("benchmark.time.sleep"), patch("builtins.print"):
                    result = monitor(["dummy-client"], {}, server, Path(folder), "phase", 5, 1024)
                self.assertEqual(result["exit_code"], 7)
                self.assertEqual(host.call_count, 2)
                self.assertEqual(ps.call_count, 6)
                samples = [json.loads(line) for line in (Path(folder) / "phase-memory.jsonl").read_text().splitlines()]
                self.assertEqual(samples[-1]["server_rss_mib"], 1)
                if cpu == "12.5":
                    self.assertEqual(samples[-1]["server_cpu_percent_average"], 12.5)
                else:
                    self.assertNotIn("server_cpu_percent_average", samples[-1])


class PostgisResourcesTests(unittest.TestCase):
    def test_writes_only_complete_docker_stats_objects(self):
        stream = BytesIO(
            b'\x1b[2J\x1b[H{"CPUPerc":"0.10%"}\n'
            b'notice from Docker\nnull\n'
            b'\x1b[2J\x1b[H{"CPUPerc":"0.20%"}\r\n'
            b'{"CPUPerc":'
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "postgres-resources.jsonl"
            write_postgres_resources(stream, path)
            self.assertEqual(
                [json.loads(line) for line in path.read_text().splitlines()],
                [{"CPUPerc": "0.10%"}, {"CPUPerc": "0.20%"}],
            )
        self.assertTrue(stream.closed)


class FailureEvidenceTests(unittest.TestCase):
    def test_tail_redacts_environment_file_header_and_structured_credentials(self):
        api_key = "file-only-key"
        formatted_key = "glk_" + "a" * 64
        session = "gls_" + "b" * 64
        with tempfile.TemporaryDirectory() as folder:
            key_path = Path(folder) / "api-key"
            key_path.write_text(api_key)
            Path(str(key_path) + ".password").write_text("fixture-password")
            log = Path(folder) / "incremental.log"
            log.write_text(f'''{api_key} {formatted_key} {session} fixture-password env-secret
Authorization: Bearer header-secret
postgresql://user:database-secret@localhost/test
{{"password": "escaped\\\" secret", "api_key": "unknown-key"}}
token=assignment-secret
Error: source table has unpublished changes
''')
            tail = failure_tail(log, {"GL_API_KEY_FILE": str(key_path), "OTHER_TOKEN": "env-secret"})
            for secret in (api_key, formatted_key, session, "fixture-password", "env-secret", "header-secret",
                           "database-secret", "escaped", "unknown-key", "assignment-secret"):
                self.assertNotIn(secret, tail)
            self.assertIn("Error: source table has unpublished changes", tail)

    def test_tail_is_bounded_and_keeps_the_final_error(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "failure.log"
            log.write_bytes(b"x" * 100000 + b"\n" + b"line\n" * 50 + b"Error: final failure\xff\n")
            tail = failure_tail(log, {})
            self.assertLessEqual(len(tail), 8192)
            self.assertLessEqual(len(tail.splitlines()), 40)
            self.assertNotIn("x", tail)
            self.assertIn("Error: final failure", tail)
            self.assertEqual(failure_tail(log.with_name("missing"), {}), "[failure log unavailable]")

    def test_monitor_persists_failure_tail_but_not_success_output(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            server = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(30)"], start_new_session=True)
            try:
                with patch("benchmark.subprocess.run", return_value=subprocess.CompletedProcess(["ps"], 0, "1024", "")):
                    failed = monitor([sys.executable, "-c", "print('Error: seed missing');raise SystemExit(7)"],
                                     os.environ.copy(), server, output, "failure", 5, 1024)
                    passed = monitor([sys.executable, "-c", "print('success output')"],
                                     os.environ.copy(), server, output, "success", 5, 1024)
                self.assertEqual(failed["exit_code"], 7)
                self.assertIn("Error: seed missing", failed["output_tail"])
                self.assertEqual(json.loads((output / "failure-process.json").read_text()), failed)
                self.assertEqual(passed["exit_code"], 0)
                self.assertNotIn("output_tail", passed)
                self.assertIsNone(server.poll())
            finally:
                stop(server)


class SupervisorTests(unittest.TestCase):
    def test_table_registration_report_and_requests_use_current_contract(self):
        fixture = {"project": "00000000-0000-0000-0000-000000000001",
                   "dataset": "00000000-0000-0000-0000-000000000002",
                   "geometry_type": "point", "dimension": 2, "features": 1}
        sent = []
        replies = [dict(dataset="registered"),
                   dict(type="Feature", id="000000000001", properties={"attributes": {}}, geometry=None),
                   dict(workspace="w"), dict(version=1), dict(changes=1)]
        def response(request, **kwargs):
            sent.append((request.full_url.rsplit("/", 1)[-1], json.loads(request.data)))
            return io.BytesIO(json.dumps(replies[len(sent) - 1]).encode())
        def sql(command, **kwargs):
            value = "gl_data_" + "0" * 32 if "SELECT storage_table" in command[-1] else "true"
            return subprocess.CompletedProcess(command, 0, value + "\n", "")
        with tempfile.TemporaryDirectory() as folder, \
             patch("benchmark.urllib.request.urlopen", side_effect=response), \
             patch("benchmark.subprocess.run", side_effect=sql), \
             patch("benchmark.time.monotonic", side_effect=[10, 12, 20, 21]), \
             patch("builtins.print"):
            register_table("http://127.0.0.1:1", "test-key", fixture, "disposable-container", Path(folder), "roads")
            report = json.loads((Path(folder) / "roads-binding.json").read_text())
        self.assertEqual(report, dict(features=1, registration_seconds=2,
                                      single_row_publish_seconds=1, changes=1, original_table_updated=True))
        self.assertEqual([action for action, _ in sent], ["create_dataset", "features", "create_workspace", "save", "publish"])
        source = sent[0][1]["postgis_table"]
        self.assertEqual(source["schema"], "business")
        self.assertEqual((source["id_column"], source["geometry_column"]), ("id", "geom"))
        self.assertEqual(sent[3][1]["edits"][0]["dataset"], "registered")

    def test_memory_signal_keeps_evidence_when_graph_capture_fails(self):
        def inspect(command, **kwargs):
            if "-outputGraph" in command:
                raise subprocess.TimeoutExpired(command, 60)
            kwargs["stdout"].write("Process is not debuggable.\n1 leak for 98304 total leaked bytes.\n")
            return subprocess.CompletedProcess(command, 1)

        with tempfile.TemporaryDirectory() as folder, patch("benchmark.subprocess.run", side_effect=inspect):
            result = native_leaks(123, folder)
            self.assertEqual(result["status"], "signal")
            self.assertEqual(result["exit_code"], 1)
            self.assertEqual(result["graph_exit_code"], 124)
            self.assertTrue(result["restricted"])
            self.assertIn("98304", (Path(folder) / "native-leaks.log").read_text())

    def test_memory_timeout_is_not_a_clean_check(self):
        with tempfile.TemporaryDirectory() as folder, patch("benchmark.subprocess.run", side_effect=subprocess.TimeoutExpired("leaks", 60)):
            result = native_leaks(123, folder)
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["exit_code"], 124)

    def test_clean_memory_check_does_not_capture_graph(self):
        with tempfile.TemporaryDirectory() as folder, patch("benchmark.subprocess.run", return_value=subprocess.CompletedProcess("leaks", 0)) as run:
            result = native_leaks(123, folder)
            self.assertEqual(result["status"], "no_signal")
            self.assertEqual(run.call_count, 1)

    def test_restricted_scan_is_not_a_clean_check(self):
        def inspect(command, **kwargs):
            kwargs['stdout'].write('Process is not debuggable.\n')
            return subprocess.CompletedProcess(command, 0)
        with tempfile.TemporaryDirectory() as folder, patch('benchmark.subprocess.run', side_effect=inspect):
            result = native_leaks(123, folder)
            self.assertEqual(result['status'], 'error')
            self.assertTrue(result['restricted'])

    def test_ports_are_unique_and_failure_is_recorded(self):
        self.assertEqual(len(set(ports(3))), 3)
        # Process lifecycle is under test; RSS sampling has no dependency on host process permissions.
        with tempfile.TemporaryDirectory() as folder, patch("benchmark.subprocess.run", return_value=subprocess.CompletedProcess(["ps"], 0, "1024", "")):
            server = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(30)"], start_new_session=True)
            try:
                result = monitor([sys.executable, "-c", "raise SystemExit(7)"], os.environ.copy(), server, Path(folder), "failure", 5, 1024)
                self.assertEqual(result["exit_code"], 7)
                self.assertTrue((Path(folder) / "failure-process.json").exists())
                timeout = monitor([sys.executable, "-c", "import time;time.sleep(30)"], os.environ.copy(), server, Path(folder), "timeout", 0.1, 1024)
                self.assertIn("exceeded", timeout["stopped_reason"])
                self.assertIsNone(server.poll())
            finally:
                stop(server)
            self.assertIsNotNone(server.poll())


if __name__ == "__main__":
    unittest.main()
