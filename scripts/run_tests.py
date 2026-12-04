#!/usr/bin/env python3
"""Run the unittest suite in parallel across worker processes using only the stdlib."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unittest
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CHUNK_SIZE = 10


def _collect_tests(suite: unittest.TestSuite) -> List[str]:
    ids: List[str] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            ids.extend(_collect_tests(item))
        else:
            ids.append(item.id())
    return ids


def build_chunks(chunk_size: int = CHUNK_SIZE) -> Tuple[int, List[List[str]]]:
    """Group tests by class and split large classes so workers share one setUpClass cleanly."""
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    all_ids = _collect_tests(suite)
    by_class: Dict[str, List[str]] = {}
    for test_id in all_ids:
        class_id = test_id.rsplit(".", 1)[0]
        by_class.setdefault(class_id, []).append(test_id)
    chunks: List[List[str]] = []
    for class_ids in by_class.values():
        for start in range(0, len(class_ids), chunk_size):
            chunks.append(class_ids[start:start + chunk_size])
    return len(all_ids), chunks


def _run_chunk(chunk: List[str], verbose: bool) -> Tuple[int, int, int, str]:
    cmd = [sys.executable, "-W", "default", "-m", "unittest"]
    if verbose:
        cmd.append("-v")
    cmd.extend(chunk)
    result = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    output = (result.stdout + result.stderr).strip()
    ran_match = re.search(r"Ran (\d+) tests? in", output)
    ran = int(ran_match.group(1)) if ran_match else len(chunk)
    skip_match = re.search(r"skipped=(\d+)", output)
    skipped = int(skip_match.group(1)) if skip_match else 0
    return result.returncode, ran, skipped, output


def main() -> int:
    parser = argparse.ArgumentParser(description="Run vogsync unit and integration tests in parallel.")
    parser.add_argument("-j", "--jobs", type=int, default=0, help="Number of parallel worker processes.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print full unittest output from each worker.")
    args = parser.parse_args()

    total_discovered, chunks = build_chunks()
    if not chunks:
        print("No tests discovered.", file=sys.stderr)
        return 1
    workers = max(1, min(args.jobs or (os.cpu_count() or 1), len(chunks)))
    started = time.perf_counter()

    total_ran = 0
    total_skipped = 0
    failures: List[str] = []

    if workers == 1:
        results = [_run_chunk(chunk, args.verbose) for chunk in chunks]
    else:
        results = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_run_chunk, chunk, args.verbose) for chunk in chunks]
            for future in as_completed(futures):
                results.append(future.result())

    for returncode, ran, skipped, output in results:
        total_ran += ran
        total_skipped += skipped
        if returncode != 0:
            failures.append(output)
        elif args.verbose and output:
            print(output)

    elapsed = time.perf_counter() - started
    for output in failures:
        print(output, file=sys.stderr)
        print("-" * 70, file=sys.stderr)

    status = "FAILED" if failures else "OK"
    extra = " (skipped={})".format(total_skipped) if total_skipped else ""
    print("Ran {} tests in {:.2f}s across {} worker(s): {}{}".format(total_ran, elapsed, workers, status, extra))
    if total_ran != total_discovered:
        print("Test count mismatch: ran {} != discovered {}.".format(total_ran, total_discovered), file=sys.stderr)
        return 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
