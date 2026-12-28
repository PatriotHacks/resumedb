"""Read an untrusted document in a process of its own, so that it can be stopped.

parsing.py checks its limits between steps, but one page, cell or pattern can take minutes and would hold up
every other request meanwhile. So text and fields are read in a separate process, which ends when it uses too much
time or memory, whatever it is doing. It gets no secrets, and what the PDF library prints about a file, which can
quote the file, goes nowhere.

    read_document(...)                       called by the views
    python -m app.services.document_reader   the other process; started by read_document() only
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from typing import Dict, Optional, Tuple

from app import safelog
from app.processes import ROOT, environment, python
from app.services.parsing import ParseLimits, UnsupportedFile, extract_text
from app.services.resume_fields import ResumeFields, extract_fields

_STARTUP_SECONDS = 5                  # allowed on top of the reading time, to start Python
_TOO_MUCH_MEMORY = 77                 # exit code
# shortcut: per server process, a queue of its own once uploads are read in the background
MAX_READERS = 4
_slots = threading.BoundedSemaphore(MAX_READERS)
# A request that waits for a reader holds one of the server's threads. With more than these waiting, a new one is told to try later.
MAX_WAITING = 8
_admitted = threading.BoundedSemaphore(MAX_READERS + MAX_WAITING)


class ReaderFailed(RuntimeError):
    """The document could not be read because of a problem on our side, not because of the file."""


class ReaderBusy(ReaderFailed):
    """Too many other documents are being read."""


def read_document(filename: str, data: bytes, limits: ParseLimits, allowed=("pdf", "docx", "text"),
                  fields_for: Optional[Dict[str, str]] = None) -> Tuple[str, Optional[ResumeFields]]:
    """(text, fields) of the document; `fields` only if `fields_for` gives the headline and name to read them with.
    Raises UnsupportedFile if the file is refused, ReaderFailed if it could not be tried."""
    job = json.dumps({"filename": filename, "limits": asdict(limits), "allowed": allowed, "fields_for": fields_for})
    if not _admitted.acquire(blocking=False):
        safelog.event("document_reader_busy", waiting=MAX_WAITING)
        raise ReaderBusy("too many documents are waiting to be read")
    try:
        if not _slots.acquire(timeout=limits.max_seconds):
            safelog.event("document_reader_busy", readers=MAX_READERS)
            raise ReaderBusy("too many documents are being read")
        try:
            done = subprocess.run(
                [python(), "-m", "app.services.document_reader"], input=job.encode() + b"\n" + data,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=limits.max_seconds + _STARTUP_SECONDS,
                cwd=ROOT, env=environment())
        except subprocess.TimeoutExpired:             # run() has stopped the process
            safelog.event("document_reader_stopped", reason="time")
            raise UnsupportedFile("This file took too long to read, so it was rejected. Please upload a simpler file.") from None
        finally:
            _slots.release()
    finally:
        _admitted.release()
    if done.returncode == _TOO_MUCH_MEMORY or done.returncode < 0:       # below 0: ended by the system, or crashed
        safelog.event("document_reader_stopped", reason="memory" if done.returncode > 0 else "signal", code=done.returncode)
        raise UnsupportedFile("This file is too complex to read, so it was rejected. Please upload a simpler file.")
    try:
        answer = json.loads(done.stdout)
    except ValueError:                                # it could not even start
        answer = {"error": "NoAnswer"}
    if "rejected" in answer:
        raise UnsupportedFile(answer["rejected"])
    if "error" in answer:
        safelog.event("document_reader_failed", error=answer["error"], at=answer.get("at"), code=done.returncode)
        raise ReaderFailed("the document reader failed")
    return answer["text"], ResumeFields(**answer["fields"]) if fields_for is not None else None


# ---- the other process ------------------------------------------------------------------------------------------

def _memory_used() -> int:
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except OSError:                                   # macOS: the highest so far, in bytes
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


def _limit(resource, kind: int, value: int) -> None:
    """Have the system hold this process to `value`. A soft or hard limit the server itself runs under stays if it is lower."""
    resource.setrlimit(kind, tuple(value if inherited == resource.RLIM_INFINITY else min(value, inherited)
                                   for inherited in resource.getrlimit(kind)))


def _enforce(limits: ParseLimits) -> None:
    """End this process when it is over a limit. On Linux the system itself refuses memory over the limit, which ends
    in a MemoryError. macOS has no such limit, so a thread watches the memory as well."""
    try:
        import resource
    except ImportError:                               # Windows: only the time limit of read_document() applies
        return
    _limit(resource, resource.RLIMIT_CPU, int(limits.max_seconds) + _STARTUP_SECONDS)     # even if the server is gone

    def watch():
        while _memory_used() <= limits.max_memory_bytes:
            time.sleep(0.02)
        os._exit(_TOO_MUCH_MEMORY)
    threading.Thread(target=watch, daemon=True).start()
    # Private memory only (RLIMIT_DATA, not RLIMIT_AS): libraries reserve far more addresses than they use.
    if sys.platform == "linux":
        _limit(resource, resource.RLIMIT_DATA, limits.max_memory_bytes)


def _main() -> None:
    job = json.loads(sys.stdin.buffer.readline())
    limits = ParseLimits(**job["limits"])
    _enforce(limits)
    try:
        text = extract_text(job["filename"], sys.stdin.buffer.read(), limits, tuple(job["allowed"]))
        fields = None if job["fields_for"] is None else asdict(extract_fields(text, **job["fields_for"]))
        answer = {"text": text, "fields": fields}
    except UnsupportedFile as exc:
        answer = {"rejected": str(exc)}
    except MemoryError:
        raise
    except Exception as exc:                          # never its message: it may quote the file
        answer = {"error": type(exc).__name__, "at": safelog.error_at(exc)}
    reply = json.dumps(answer)
    # The watching thread looks only now and then, and can miss a peak reached just before the end.
    if sys.platform != "win32" and _memory_used() > limits.max_memory_bytes:
        os._exit(_TOO_MUCH_MEMORY)
    sys.stdout.write(reply)


if __name__ == "__main__":
    try:
        _main()
    except MemoryError:
        os._exit(_TOO_MUCH_MEMORY)
