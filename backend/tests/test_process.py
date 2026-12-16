import threading
import time

from reformat.jobs.process import run_process


def noop():
    pass


def slow():
    time.sleep(30)


def test_process_success():
    assert run_process(noop, timeout=10, cancel=threading.Event()) == "succeeded"


def test_process_timeout():
    assert run_process(slow, timeout=0.1, cancel=threading.Event()) == "timed_out"


def test_process_cancellation():
    cancel = threading.Event()
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    try:
        assert run_process(slow, timeout=10, cancel=cancel) == "cancelled"
    finally:
        timer.cancel()
        timer.join()
