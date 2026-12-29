"""Periodic Core process resource sampling tests."""

import resource_monitor


class FakeLogger:
    def __init__(self):
        self.records = []
        self.exceptions = 0

    def info(self, message, *args):
        self.records.append((message, args))

    def exception(self, _message):
        self.exceptions += 1


def test_resource_monitor_logs_periodically_and_reports_cpu(monkeypatch):
    times = iter((0.0, 10.0, 11.0))
    cpu_times = iter((1.0, 3.0))
    monkeypatch.setattr(
        resource_monitor,
        "get_process_memory_mb",
        lambda: {"resident_mb": 100.0, "private_mb": 80.0},
    )
    logger = FakeLogger()
    monitor = resource_monitor.ProcessResourceMonitor(
        interval_sec=10,
        clock=lambda: next(times),
        cpu_clock=lambda: next(cpu_times),
    )

    assert monitor.log_if_due(logger) is True
    assert monitor.log_if_due(logger) is True
    assert monitor.log_if_due(logger) is False
    assert len(logger.records) == 2
    assert logger.records[1][1][-1] == "20.0"


def test_process_memory_metrics_have_documented_fields():
    metrics = resource_monitor.get_process_memory_mb()

    assert metrics["resident_mb"] > 0
    assert metrics["private_mb"] is None or metrics["private_mb"] > 0


def test_directory_size_counts_files_and_returns_zero_for_missing_paths(tmp_path):
    root = tmp_path / "chroma"
    nested = root / "nested"
    nested.mkdir(parents=True)
    (root / "one.bin").write_bytes(b"abc")
    (nested / "two.bin").write_bytes(b"12345")

    assert resource_monitor.get_directory_size_bytes(str(root)) == 8
    assert resource_monitor.get_directory_size_bytes(str(tmp_path / "missing")) == 0
