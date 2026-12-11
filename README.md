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

The project needs Python 3.11 or newer, PySpice 1.5 and ngspice with its shared library, libngspice. Run every command from the repository root. The published measurements use ngspice 47. Distribution packages of older versions pass the test suite, but their numerical results have not been compared with the published ones.

### macOS ARM64

Use a native ARM64 Homebrew Python and ngspice.

```sh
brew install python@3.12 ngspice libngspice
"$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

The validated environment used Python 3.12.14, PySpice 1.5 and Homebrew ngspice/libngspice 47. Homebrew's shared library discovery worked on the test machine. If the loader cannot locate the dylib, set the following variable before starting Python.

```sh
export NGSPICE_LIBRARY_PATH="$(brew --prefix libngspice)/lib/libngspice.dylib"
```

### Linux

On Debian and Ubuntu install the distribution's ngspice program and runtime library. The backend finds `libngspice.so.0` without the `-dev` package.

```sh
sudo apt-get install python3 python3-venv ngspice libngspice0
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

The suite passes with the packaged ngspice 42 on Ubuntu 24.04 and ngspice 39 on Debian 12. For the validated version, build ngspice 47 from the [release source](https://sourceforge.net/projects/ngspice/files/ng-spice-rework/47/) twice, once for the library and once for the program, then refresh the loader cache. Install `build-essential bison flex libreadline-dev` first.

```sh
mkdir build-lib && cd build-lib && ../configure --with-ngshared --enable-cider --disable-debug && make -j && sudo make install && cd ..
mkdir build-bin && cd build-bin && ../configure --enable-cider --disable-debug --without-x && make -j && sudo make install && cd ..
sudo ldconfig
```

On Ubuntu 24.04 this build reproduces the published characterization summary exactly.

### Windows

Use 64-bit Python 3.11 or newer from python.org or winget. The installer downloads the official ngspice 47 packages, checks their checksums and places them in `%LOCALAPPDATA%\Programs\ngspice`, where the backend finds them. It needs no PATH change and no administrator rights.

```powershell
py -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python scripts\install_ngspice_windows.py
python -m pytest -q
```

The official packages need three corrections, which the installer applies. The shared-library package lacks two DLLs that `ngspice.dll` imports. Its startup script loads code models from a fixed `C:\Spice64` path. The program package's startup script selects ASCII raw output. On Windows `ngspice.exe` is a GUI program, so the backend uses the console build `ngspice_con.exe`. This setup was verified with Python 3.11 on Windows 11. Set `PYTHONUTF8=1` if experiment scripts fail to print units such as μs in a non-UTF-8 console.

### Locating ngspice

The backend loads libngspice through PySpice and retries a failed shared run with the console program. These variables override discovery on any platform.

| Variable | Meaning |
|---|---|
| `NGSPICE_LIBRARY_PATH` | Full path of the shared library |
| `NGSPICE_EXECUTABLE` | Console program used for batch runs and benchmarks |
| `NGSPICE_HOME` | Windows only: folder holding `Spice64` and `Spice64_dll`, if not the default |

PySpice 1.5 warns that ngspice 47 is unsupported. The divider, pixel and full-array transients work through the shared interface. PySpice treats any ngspice stderr message as a command failure. The runner accepts known informational notes, completed dynamic-gmin stepping and the solver name, when data rows were returned. For other shared command failures it retries the saved deck with the ngspice program and reads its binary or ASCII raw output. Older releases word their gmin notes differently, so more of their runs take this slower path. Both paths reject nonfinite data. Acquisition checks the final simulation time.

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

Each frame starts at an absolute time in seconds and specifies a linear fraction of the per-pixel full-scale optical power. A 20 ns ramp connects successive different levels. The last frame persists. Netlists run independently with `ngspice -b -r camera.raw results/checker10.cir`.

## Characterize and inspect

```sh
python -m experiments.run results/characterization
python -m pip install -r requirements-ui.txt
python -m streamlit run app.py
```

The characterization runner writes plots, CSV tables, measured summaries and the decks used for each sweep. The local Streamlit instrument previews the input, runs acquisitions on demand and displays pixelated output, ADC codes, clipping, histogram and selectable node waveforms. It retains each session's latest acquisition under `results/ui/`. A default 10×10 checkerboard took approximately 3.2 s on the validation host. Scene, timing, solver version and host affect runtime.
