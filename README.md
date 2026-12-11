# SPICE monochrome camera

This Analog Schemotechnics project simulates one exposure of a discrete global-shutter camera. The default netlist contains 100 integration nodes, 200 analog memories and a shared differential readout, gain stage, filter and ADC driver. Every output code comes from a timed sample of its simulated ADC-driver output. Python generates light and control stimuli and performs the final ideal quantization.

[Electrical design, schematics and timing](docs/design.md) · [Experimental results](docs/measurements.md) · [Generated 100-pixel netlist](results/checker10.cir)

## Component camera

Select the component profile for the S5971 sensor, ALD1106 transistor switches, TL081 analog path and 1N4148 compressor. Set independent height and width, physical bank count and probe coordinates from the CLI or Streamlit. Existing invocations select the original reference circuit.

```sh
python -m camera.cli checkerboard --model components --height 4 --width 8 --channels 2 --partitioned --out results/rectangular
```

[Component schematics, timing and BOM](docs/component-camera.md) · [Device models and sources](camera/circuits/models/README.md) · [Component and scalability measurements](docs/phase2-results.md)

## Install

Needs Python 3.11+, PySpice 1.5 and ngspice with its shared library. The published results use ngspice 47. Run from the repository root.

**macOS**

```sh
brew install python@3.12 ngspice libngspice
python3.12 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

If the library is not found, `export NGSPICE_LIBRARY_PATH="$(brew --prefix libngspice)/lib/libngspice.dylib"`.

**Linux (Debian/Ubuntu)**

```sh
sudo apt-get install python3-venv ngspice libngspice0
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

**Windows**

```powershell
py -m venv .venv; .venv\Scripts\activate
python -m pip install -r requirements.txt
python scripts\install_ngspice_windows.py
python -m pytest -q
```

The script installs ngspice 47 into `%LOCALAPPDATA%\Programs\ngspice` and fixes the official packages so PySpice can use them. No PATH change is needed.

To use an ngspice installed elsewhere, set `NGSPICE_LIBRARY_PATH` (shared library), `NGSPICE_EXECUTABLE` (console program) or, on Windows, `NGSPICE_HOME`. If a shared-library run fails, the backend retries it with the ngspice program.

## Acquire

```sh
python -m camera.cli horizontal --out results/gradient
python -m camera.cli path/to/photo.jpg --exposure 0.005 --gain 2 --bits 10 --out results/photo
python -m camera.cli moving --compressed --slot 0.000040 --out results/motion
python -m camera.cli checkerboard --rows 2 --cols 2 --no-cds
python -m camera.cli --help
python -m examples.test_card
```

Patterns include `uniform`, `horizontal`, `vertical`, `checkerboard`, `point` and `moving`. Options use SI units, apart from temperature in degrees Celsius and dimensionless settings. A capture writes a standalone netlist, the acquisition settings in JSON, a voltage matrix in volts, an integer ADC matrix, an 8-bit display PNG and compressed NumPy waveforms. Row zero is the top of the image. The PNG maps the entire ADC code range to grayscale. Use the CSV for numerical analysis. Choose a new output directory to retain an earlier run.

```python
from pathlib import Path
import numpy as np
from camera.sensor.config import Config
from camera.simulation.acquire import acquire

cfg = Config(rows=2, cols=2, exposure=0.005, gain=2)
initial = np.array([[0., 0.25], [0.5, 1.]])
frames = [(0., initial), (0.006, 1 - initial)]
capture = acquire(cfg, frames, Path("results/api/camera.cir"))
print(capture.codes)
```

Each frame starts at an absolute time in seconds and specifies a linear fraction of the per-pixel full-scale optical power. A 20 ns ramp connects successive different levels. The last frame persists. Netlists run independently with `ngspice -b -r camera.raw results/checker10.cir`, using `ngspice_con` on Windows.

## Characterize and inspect

```sh
python -m experiments.run results/characterization
python -m pip install -r requirements-ui.txt
python -m streamlit run app.py
```

The characterization runner writes plots, CSV tables, measured summaries and the decks used for each sweep. The local Streamlit instrument previews the input, runs acquisitions on demand and displays pixelated output, ADC codes, clipping, histogram and selectable node waveforms. It retains each session's latest acquisition under `results/ui/`. Scene, timing, solver version and host affect runtime.

## Performance

Reference arrays of 32 pixels or more are solved as verified, parallel readout segments by default. A segment deck contains the shared readout chain, one window of pixels and a warm-up run of the pixels read just before it. Neighbouring segments are cross-checked to 1/16 of a 12-bit LSB (50 µV), and any segment that disagrees is re-solved with a longer warm-up. Against the single-deck solve, every tested scene differs by under 1 µV at the ADC apertures, with identical codes. Physical component banks run in parallel. On a 14-core M3 Max:

| Capture | Before | Now |
|---|---:|---:|
| Reference 10×10 | 2.9 s | 0.15 s |
| Reference 32×32 | 251 s | 1.0 s |
| Reference 128×128 | ≈ 18 h (extrapolated) | 18.6 s |
| Components 10×10, 10 partitioned banks | 12.7 s | 2.0 s |
| Components 10×10, one bank | 122 s | 122 s (needs one coupled solve) |

`--solver monolithic` restores the single-deck solve. `--segment` sets the pixels per segment, and `--workers` caps the number of parallel ngspice processes. Parallel solves need the ngspice console program; without it, decks run one at a time through the shared library. Each capture writes `solve.json`, which records the solver, the deck count and the measured segment agreement. [Method, verification and limits](docs/performance.md)
