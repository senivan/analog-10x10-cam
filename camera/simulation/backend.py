"""Execute the saved deck with PySpice. Retry shared-interface errors in batch.

libngspice is a process-wide singleton, so shared-library runs are serialized.
Independent decks run concurrently as separate ngspice batch processes, which
produce bit-identical results to the shared interface.

Locating ngspice, in order of precedence:

* ``NGSPICE_EXECUTABLE`` and ``NGSPICE_LIBRARY_PATH`` name the console program
  and the shared library explicitly, on any platform.
* On Windows, ``NGSPICE_HOME`` (default ``%LOCALAPPDATA%\\Programs\\ngspice``)
  holds the official ``Spice64`` and ``Spice64_dll`` folders, as installed by
  ``scripts/install_ngspice_windows.py``.
* Otherwise the programs on ``PATH`` and the platform's library search.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import ctypes.util
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter

import numpy as np
from PySpice.Spice.NgSpice.Shared import NgSpiceShared, NgSpiceCommandError

StatusCallback = Callable[[str], None] | None

_lock = Lock()
_library_configured = False
_dll_directories = []


def windows_home() -> Path:
    default = Path(os.environ.get("LOCALAPPDATA", "~")) / "Programs" / "ngspice"
    return Path(os.environ.get("NGSPICE_HOME", default)).expanduser()


def executable() -> str:
    """The ngspice console program used for batch runs."""
    if os.environ.get("NGSPICE_EXECUTABLE"):
        return os.environ["NGSPICE_EXECUTABLE"]
    if os.name == "nt":
        # On Windows ngspice.exe is the GUI build and writes nothing to stdout.
        local = windows_home() / "Spice64" / "bin" / "ngspice_con.exe"
        found = shutil.which("ngspice_con") or (local.exists() and str(local))
        if found:
            return found
    return shutil.which("ngspice") or "ngspice"


def _configure_library() -> None:
    """Point PySpice 1.5 at libngspice where its own defaults miss it."""
    global _library_configured
    if _library_configured:
        return
    _library_configured = True
    override = os.environ.get("NGSPICE_LIBRARY_PATH")
    if os.name == "nt":
        dll = Path(override or NgSpiceShared.LIBRARY_PATH.format(""))
        if not override and not dll.exists():
            dll = windows_home() / "Spice64_dll" / "dll-vs" / "ngspice.dll"
        # PySpice derives SPICE_LIB_DIR, which locates spinit, from NGSPICE_PATH.
        # It leaves NGSPICE_PATH unset when NGSPICE_LIBRARY_PATH is given.
        NgSpiceShared.NGSPICE_PATH = dll.parent.parent
        NgSpiceShared.LIBRARY_PATH = str(dll)
        if dll.parent.is_dir():
            _dll_directories.append(os.add_dll_directory(str(dll.parent)))
    elif not override and sys.platform.startswith("linux"):
        # Debian and Ubuntu runtime packages ship only libngspice.so.0, while
        # PySpice asks for the unversioned development name.
        found = ctypes.util.find_library("ngspice")
        if found:
            NgSpiceShared.LIBRARY_PATH = found


# Messages ngspice writes to stderr during an analysis that succeeds. Version 47
# reports completed gmin stepping; earlier releases also name the solver.
_NOTE = re.compile(
    r"Note: (Starting dynamic gmin stepping|Dynamic gmin stepping completed)"
    r"|Using \w+(?: [\d.]+)? as Direct Linear Solver"
)


def informational(stderr: str) -> bool:
    """True if stderr holds only known notes, with every gmin stepping finished."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    started = lines.count("Note: Starting dynamic gmin stepping")
    finished = lines.count("Note: Dynamic gmin stepping completed")
    return (
        bool(lines)
        and all(_NOTE.fullmatch(line) for line in lines)
        and started == finished
    )


class _NgspiceProgress:
    """Throttle raw ngspice output into readable status updates."""

    _KEYWORDS = (
        "gmin stepping",
        "initial transient",
        "doing analysis",
        "no. of data rows",
        "direct linear solver",
        "error",
        "warning",
        "aborted",
    )

    def __init__(
        self, on_status: StatusCallback, mode: str, min_interval: float = 0.35
    ):
        self._on_status = on_status
        self._mode = mode
        self._min_interval = min_interval
        self._last_emit = 0.0
        self._last_text = ""
        self._seen_reference = False

    def important(self, text: str) -> bool:
        lower = text.lower()
        if any(word in lower for word in self._KEYWORDS):
            return True
        if not self._seen_reference and "reference value" in lower:
            self._seen_reference = True
            return True
        return False

    def handle(self, raw_line: str) -> None:
        if self._on_status is None:
            return
        text = raw_line.strip()
        for prefix in ("stdout", "stderr"):
            if text == prefix or text.startswith(prefix + " "):
                text = text[len(prefix) :].strip()
                break
        if not text or text == self._last_text:
            return
        now = perf_counter()
        if self.important(text) or now - self._last_emit >= self._min_interval:
            self._last_emit = now
            self._last_text = text
            self._on_status(f"ngspice ({self._mode}): {text}")


def _batch(path: Path, on_status: StatusCallback = None) -> dict[str, np.ndarray]:
    with TemporaryDirectory() as directory:
        raw = Path(directory) / "plot.raw"
        proc = subprocess.Popen(
            [executable(), "-n", "-b", "-r", str(raw), str(path.resolve())],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
        )
        progress = _NgspiceProgress(on_status, "batch")
        output_lines: list[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            output_lines.append(line)
            progress.handle(line)
        proc.wait()
        if proc.returncode or not raw.exists():
            raise RuntimeError(f"{path}: {''.join(output_lines)}")
        return read_raw(raw)


def read_raw(raw: Path) -> dict[str, np.ndarray]:
    """Read a real or complex ngspice raw file, binary or ASCII, LF or CRLF."""
    content = raw.read_bytes()
    section = re.search(rb"^(Binary|Values):\r?\n", content, re.MULTILINE)
    if section is None:
        raise RuntimeError(f"{raw}: no data section")
    header = content[: section.start()].decode().replace("\r\n", "\n")
    metadata, variables = header.split("Variables:\n", 1)
    fields = dict(line.split(":", 1) for line in metadata.splitlines() if ":" in line)
    n = int(fields["No. Variables"])
    points = int(fields["No. Points"])
    names = [
        (
            line.split()[1][2:-1] + "#branch"
            if line.split()[1].startswith("i(")
            else line.split()[1].removeprefix("v(").removesuffix(")")
        )
        for line in variables.splitlines()
        if line.strip()
    ]
    complex_data = "complex" in fields["Flags"]
    payload = content[section.end() :]
    if section[1] == b"Binary":
        dtype = np.complex128 if complex_data else np.float64
        values = np.frombuffer(payload, dtype=dtype, count=points * n)
    else:
        # Each point is its index followed by one value per variable.
        tokens = np.array(payload.decode().split()[: points * (n + 1)])
        tokens = tokens.reshape(points, n + 1)[:, 1:].ravel()
        if complex_data:
            pairs = np.char.split(tokens, ",").tolist()
            values = np.array([complex(float(a), float(b)) for a, b in pairs])
        else:
            values = tokens.astype(np.float64)
    return dict(zip(names, values.reshape(points, n).T, strict=True))


def simulate(
    deck: str, path: Path, *, on_status: StatusCallback = None
) -> dict[str, np.ndarray]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(deck, encoding="utf-8")
    if on_status is not None:
        on_status(f"Writing deck {path.name} ({len(deck):,} bytes)")
    with _lock:
        try:
            _configure_library()
            if on_status is not None:
                on_status(f"Loading {path.name} into ngspice (shared)")
            engine = NgSpiceShared.new_instance()
            orig_send_char = engine.send_char
            progress = _NgspiceProgress(on_status, "shared")
            if on_status is not None:

                def _forward_char(message, ngspice_id):
                    progress.handle(message)
                    return orig_send_char(message, ngspice_id)

                engine.send_char = _forward_char
            engine.load_circuit(deck)
            try:
                if on_status is not None:
                    on_status(f"Running ngspice simulation for {path.name} (shared)")
                try:
                    engine.run()
                except NgSpiceCommandError:
                    # PySpice 1.5 treats every stderr message as an error.
                    if (
                        not informational(engine.stderr)
                        or "No. of Data Rows" not in engine.stdout
                    ):
                        raise
                if on_status is not None:
                    on_status(f"Extracting waveforms from {path.name}")
                plot = engine.plot(None, engine.last_plot)
                data = {
                    name: np.asarray(vec.to_waveform()).copy()
                    for name, vec in plot.items()
                }
            finally:
                engine.send_char = orig_send_char
                engine.destroy()
                engine.remove_circuit()
        except (OSError, NgSpiceCommandError) as error:
            logging.getLogger(__name__).warning(
                "Retrying %s in ngspice batch mode (%s)", path, error
            )
            if on_status is not None:
                on_status(
                    f"Shared ngspice unavailable ({type(error).__name__}); retrying {path.name} in batch mode"
                )
            data = _batch(path, on_status=on_status)
    return _checked(data, path)


def _checked(data, path):
    if not data or any(not np.isfinite(v).all() for v in data.values()):
        raise RuntimeError(f"Invalid simulation results for {path}")
    return data


def simulate_batch(
    deck: str, path: Path, *, on_status: StatusCallback = None
) -> dict[str, np.ndarray]:
    """Run one deck in its own ngspice process. Safe to call from threads."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(deck, encoding="utf-8")
    if on_status is not None:
        on_status(f"Running {path.name} in batch ngspice ({len(deck):,} bytes)")
    return _checked(_batch(path, on_status=on_status), path)


def workers(requested: int | None = None) -> int:
    return requested if requested and requested > 0 else os.cpu_count() or 1


def concurrency(jobs: int, simulator=simulate, requested: int | None = None) -> int:
    """Processes used for ``jobs`` decks. A custom simulator (for example a
    benchmark meter) and hosts without the ngspice executable run one at a time."""
    if simulator is not simulate or shutil.which(executable()) is None:
        return 1
    return max(1, min(jobs, workers(requested)))


def _invoke_simulator(simulator, deck: str, path: Path, on_status: StatusCallback):
    if on_status is None:
        return simulator(deck, path)
    import inspect

    params = inspect.signature(simulator).parameters
    accepts_status = "on_status" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    if accepts_status:
        return simulator(deck, path, on_status=on_status)
    return simulator(deck, path)


def run_all(
    jobs,
    simulator=simulate,
    requested: int | None = None,
    *,
    on_status: StatusCallback = None,
):
    """Simulate (deck, path) jobs and return their data in order."""
    jobs = list(jobs)
    count = concurrency(len(jobs), simulator, requested)
    if count == 1:
        return [
            _invoke_simulator(simulator, deck, path, on_status) for deck, path in jobs
        ]
    safe_status = None
    if on_status is not None:
        emit_lock = Lock()

        def safe_status(msg: str) -> None:
            with emit_lock:
                on_status(msg)

    with ThreadPoolExecutor(count) as pool:
        return list(
            pool.map(
                lambda job: simulate_batch(*job, on_status=safe_status),
                jobs,
            )
        )
