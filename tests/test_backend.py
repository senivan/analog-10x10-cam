"""Raw-file reading and ngspice discovery, independent of the camera circuit."""

import shutil
import subprocess

import numpy as np
import pytest

from camera.simulation import backend
from camera.simulation.backend import read_raw


def raw_file(path, values, names, *, binary, newline, complex_data):
    points, n = values.shape
    header = [
        "Title: synthetic",
        "Date: Thu Jan  1 00:00:00 2026",
        "Plotname: Transient Analysis",
        f"Flags: {'complex' if complex_data else 'real'}",
        f"No. Variables: {n}",
        f"No. Points: {points}",
        "Variables:",
        *(f"\t{i}\t{name}\tvoltage" for i, name in enumerate(names)),
        "Binary:" if binary else "Values:",
    ]
    text = newline.join(header) + newline
    if binary:
        dtype = np.complex128 if complex_data else np.float64
        payload = values.astype(dtype).tobytes()
    else:
        number = (
            (lambda v: f"{v.real:.15e},{v.imag:.15e}")
            if complex_data
            else (lambda v: f"{v.real:.15e}")
        )
        lines = []
        for k, row in enumerate(values):
            lines.append(f" {k}\t{number(row[0])}")
            lines.extend(f"\t{number(v)}" for v in row[1:])
        payload = (newline.join(lines) + newline).encode()
    path.write_bytes(text.encode() + payload)


@pytest.mark.parametrize("binary", [True, False])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("complex_data", [False, True])
def test_read_raw_formats(tmp_path, binary, newline, complex_data):
    rng = np.random.default_rng(1)
    values = rng.normal(size=(5, 3))
    if complex_data:
        values = values + 1j * rng.normal(size=values.shape)
    path = tmp_path / "plot.raw"
    names = ["time", "v(out)", "i(vdd)"]
    raw_file(
        path, values, names, binary=binary, newline=newline, complex_data=complex_data
    )
    data = read_raw(path)
    assert list(data) == ["time", "out", "vdd#branch"]
    for column, name in zip(values.T, data):
        np.testing.assert_allclose(data[name], column, rtol=1e-14)


def test_read_raw_rejects_missing_data(tmp_path):
    path = tmp_path / "plot.raw"
    path.write_text("Title: empty\nNo. Variables: 1\nNo. Points: 0\nVariables:\n")
    with pytest.raises(RuntimeError, match="no data section"):
        read_raw(path)


GMIN = "Note: Starting dynamic gmin stepping\nNote: Dynamic gmin stepping completed\n"


@pytest.mark.parametrize(
    "stderr, expected",
    [
        (GMIN, True),
        ("Using SPARSE 1.3 as Direct Linear Solver\n", True),
        ("Using KLU as Direct Linear Solver\n" + GMIN, True),
        ("", False),
        ("Note: Starting dynamic gmin stepping\n", False),
        (GMIN + "Error: no such vector out\n", False),
        ("doAnalyses: TRAN:  Timestep too small\n", False),
    ],
)
def test_informational_stderr(stderr, expected):
    assert backend.informational(stderr) is expected


def test_executable_override(monkeypatch):
    monkeypatch.setenv("NGSPICE_EXECUTABLE", "/opt/spice/ngspice")
    assert backend.executable() == "/opt/spice/ngspice"


@pytest.mark.skipif(
    shutil.which(backend.executable()) is None, reason="ngspice program not found"
)
def test_ngspice_ascii_and_binary_agree(tmp_path):
    (tmp_path / "rc.cir").write_text(
        """rc
V1 in 0 PULSE(0 1 1u 10n 10n 5u 10u) AC 1
R1 in out 1k
C1 out 0 1n
.control
tran 10n 20u
set filetype=ascii
write tran_ascii.raw
set filetype=binary
write tran_binary.raw
ac dec 10 1k 10meg
set filetype=ascii
write ac_ascii.raw
set filetype=binary
write ac_binary.raw
quit
.endc
.end
"""
    )
    subprocess.run(
        [backend.executable(), "-n", "-b", "rc.cir"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    for analysis in ("tran", "ac"):
        assert b"\nValues:" in (tmp_path / f"{analysis}_ascii.raw").read_bytes()
        assert b"\nBinary:" in (tmp_path / f"{analysis}_binary.raw").read_bytes()
        ascii_data = read_raw(tmp_path / f"{analysis}_ascii.raw")
        binary_data = read_raw(tmp_path / f"{analysis}_binary.raw")
        assert ascii_data.keys() == binary_data.keys()
        assert "out" in binary_data
        for name in binary_data:
            np.testing.assert_allclose(
                ascii_data[name], binary_data[name], rtol=1e-12, atol=1e-30
            )
