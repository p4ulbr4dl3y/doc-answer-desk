"""The per-backend worker thread: paddle must be entered from one thread, always."""

from __future__ import annotations

import threading

import anyio
from ocrrag_plugin_ocr_paddle.backend import Worker


def test_worker_keeps_calls_on_one_thread_across_event_loops() -> None:
    # Paddle keeps process-wide state bound to the thread that ran inference: after a
    # layout pass, a second page in a fresh event loop died with `std::exception`.
    worker = Worker("test")
    try:
        built = worker.call(threading.get_ident)
        first = anyio.run(worker.run, threading.get_ident)
        second = anyio.run(worker.run, threading.get_ident)
    finally:
        worker.aclose()

    assert built == first == second
    assert first != threading.get_ident()
