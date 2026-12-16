"""Supervised child-process execution for the persistent queue dispatcher."""

import multiprocessing
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor


class ProcessRunner:
    """Bound active child processes; callers must separately bound queued submissions."""

    def __init__(self, max_workers: int):
        self.executor = ThreadPoolExecutor(max_workers=max_workers)

    def submit(self, target: Callable[[], None], *, timeout: float, cancel: threading.Event):
        return self.executor.submit(run_process, target, timeout=timeout, cancel=cancel)

    def close(self):
        # Caller must signal all cancellation events before shutdown.
        self.executor.shutdown(wait=True, cancel_futures=True)


def run_process(target: Callable[[], None], *, timeout: float, cancel: threading.Event) -> str:
    """Run a top-level, picklable target. Outputs belong on disk, never in IPC buffers."""
    if cancel.is_set():
        return "cancelled"
    process = multiprocessing.get_context("spawn").Process(target=target)
    process.start()
    deadline = time.monotonic() + timeout
    try:
        while process.is_alive():
            if cancel.is_set():
                return "cancelled"
            if time.monotonic() >= deadline:
                return "timed_out"
            process.join(timeout=0.05)
        return "succeeded" if process.exitcode == 0 else "failed"
    finally:
        if process.is_alive():
            process.terminate()
            process.join(timeout=1)
        if process.is_alive():
            process.kill()
            process.join()
        process.close()
