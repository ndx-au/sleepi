"""Check published Linux comparison tables and CPU prose against raw evidence."""

from copy import deepcopy
from pathlib import Path
import argparse
import json
import re

from .p22_comparison import validate_comparison_report


TABLE_METRICS = (
    ("idle_cpu_percent", "{:.2f}%", 1),
    ("idle_rss_bytes", "{:.2f} MiB", 1024**2),
    ("idle_pss_bytes", "{:.2f} MiB", 1024**2),
    ("cli_check_latency_ms", "{:.2f} ms", 1),
    ("daemon_startup_ms", "{:.2f} ms", 1),
    ("wake_upstream_ready_ms", "{:.2f} ms", 1),
    ("wake_application_ready_ms", "{:.2f} ms", 1),
    ("wake_proxy_ready_ms", "{:.2f} ms", 1),
    ("proxy_request_p50_ms", "{:.2f} ms", 1),
    ("proxy_request_p95_ms", "{:.2f} ms", 1),
    ("proxy_stream_mib_per_s", "{:.2f} MiB/s", 1),
    ("install_time_ms", "{:,.2f} ms", 1),
    ("install_footprint_bytes", "{:.2f} MiB", 1024**2),
    ("install_dep_count", "{:.0f}", 1),
)
CPU_PROSE = re.compile(
    r"(\d+\.\d+) and (\d+\.\d+) seconds and recorded (\d+) and (\d+) CPU ticks respectively"
)


def check_published(markdown, report):
    validate_comparison_report(report)
    rows = [report["runtimes"][runtime] for runtime in ("python", "rust")]
    lines = markdown.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| Daemon CPU,"))
    for index, (key, template, scale) in enumerate(TABLE_METRICS, start):
        cells = [cell.strip() for cell in lines[index].split("|")[2:4]]
        if cells != [template.format(row[key] / scale) for row in rows]:
            raise ValueError(f"{key}: published metric differs from source run")
    observed = [row["observations"] for row in rows]
    match = CPU_PROSE.search(markdown)
    expected = tuple(f"{row['idle_actual_seconds']:.3f}" for row in observed) + tuple(
        str(row["idle_cpu_ticks"]) for row in observed
    )
    if not match or match.groups() != expected:
        raise ValueError("published CPU prose disagrees with raw observations")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("markdown", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    markdown = args.markdown.read_text()
    report = json.loads(args.report.read_text())
    check_published(markdown, report)

    match = CPU_PROSE.search(markdown)
    edited = markdown[:match.start(4)] + str(int(match[4]) + 1) + markdown[match.end(4):]
    changed_ticks = deepcopy(report)
    changed_ticks["runtimes"]["rust"]["observations"]["idle_cpu_ticks"] += 1
    for text, data in ((edited, report), (markdown, changed_ticks)):
        try:
            check_published(text, data)
        except ValueError as error:
            print(f"Known-bad control rejected: {error}")
        else:
            raise AssertionError("edited CPU evidence passed the publication gate")
    print("Published metrics, duration and CPU ticks agree with the source run.")


if __name__ == "__main__":
    main()
