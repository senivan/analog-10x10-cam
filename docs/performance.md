# Simulation performance

All acquisitions are transient SPICE solves, so runtime is ngspice time. In a monolithic capture, Python deck construction and sampling take under 1 % of it. Numbers on this page were measured on a 14-core Apple M3 Max with ngspice 47. Scenes are random uniform light unless noted.

## Why the original solve was slow

A monolithic frame solves every pixel at every timestep. The readout adds about 124 accepted timepoints per pixel slot, because each select edge forces a breakpoint and the tight tolerances (reltol 2e-5, vntol 0.1 µV) follow the settling closely. So the number of timepoints grows with the pixel count N², and so does the cost of each timepoint (device evaluation was 53 % of the 10×10 solve; LU factor and solve 25 %). Runtime therefore grows as **N⁴**:

| Reference circuit, one deck | 10×10 | 20×20 | 32×32 | 64×64 | 128×128 |
|---|---:|---:|---:|---:|---:|
| Wall time | 2.9 s | 33–46 s | 251 s | ≈ 1 h (extrapolated) | ≈ 18 h (extrapolated) |

Solver options do not change this. KLU was 7 % slower at 10×10 and aborts on the component circuit. Relaxing reltol to 1e-4 saves 25 % at a cost of 44 µV. Default tolerances save 47 % but err by 0.67 mV, close to a 12-bit LSB (0.81 mV).

## Segmented readout (reference circuit)

In the reference circuit, pixels share only ideal sources (supply, reset reference, reset and track gates) and the two read buses. A pixel touches the buses only while it is selected, through a 1e14 Ω open switch the rest of the time. Leaving a pixel out of a deck therefore changes no other node, except through those open switches (≈1e-12 relative).

`solver=segmented` splits the row-major scan into windows of `segment` pixels (default 16, or twice the warm-up). Each window becomes a separate deck. It holds the shared readout chain, the window's pixels and a **warm-up** run of the pixels read just before the window. The warm-up reproduces the chain's memory of earlier pixels: bus charge, PGA and filter state. Every deck keeps absolute time, so exposure, hold droop and aperture times are unchanged. The decks run as independent ngspice batch processes, one per CPU. Batch and shared-library runs of the same deck are bit-identical.

- **Initial warm-up.** It is `ceil(12 τ / slot) + 1` pixels, where τ is the slowest chain pole (filter τ, or the PGA at high gain). That is 2 pixels at 40 µs and 7 at 4 µs.
- **Self-check.** The last warm-up pixel is also owned by the previous window. If the two solves of that pixel differ by more than 1/16 of a 12-bit LSB (50 µV; finer at higher resolution), the window's warm-up doubles and it is solved again. The fallback is a full history from pixel 0, which equals the monolithic solve. `camera.segments.json` and `solve.json` record each window's warm-up and measured overlap error.
- **Idle hold.** A segment deck holds both buses at the reset level until its first pixel, through the same switch model. Without a driver, the floating 1 TΩ buses needed 2.6 times more Newton iterations during the idle scan. Warm-up pixels flush this state.
- **Output.** Waveforms are stitched into one record. Each slot comes from the deck that owns it, and reset and exposure come from the probe pixel's deck. ADC codes are sampled from the stitched `adc` trace, so code provenance is checked exactly as before. A standalone monolithic `camera.cir` is still written for every capture.

`solver=auto` (the default) segments reference arrays of 32 pixels or more. `solver=monolithic` restores the single-deck solve.

With `noise=True` segmentation stays exact. Every noise sample comes from a stream keyed by the seed and the pixel or amplifier, so a segment deck receives the same samples as the monolithic deck. Agreement is 0.5 nV at 10×10, and a noisy 10×10 frame takes 5.2 s instead of 117 s. ngspice `trnoise` could not give this because it shares one global generator. [Details](measurements.md#segmented-solver-with-noise)

### Agreement with the monolithic solve

| Case (10×10 unless noted) | Max \|ΔV\| at ADC apertures | Codes changed |
|---|---:|---:|
| Random light, 40 µs slot | 0.37 µV | 0 |
| Random light, 4 µs slot (unsettled chain) | 0.49 µV | 0 |
| Gain 16, 1 ms | 0.32 µV | 0 |
| Diode compression | 0.36 µV | 0 |
| Checkerboard, 5 % capacitor tolerance | 0.15 µV | 0 |
| Moving scene, CDS bypassed, −30 mV reset offset | 0.80 µV | 0 |
| Random 20×20 | 0.38 µV | 0 |
| Random 32×32 | 0.38 µV | 0 |
| Test card (vs committed original result) | 0.31 µV | 0 |

The largest difference is about 1/1000 of a 12-bit LSB. It is the same order as differences from adaptive timestep placement alone. The tables were measured before the CDS bus buffers were added. Re-run afterwards, the five 10×10 cases checked agree within 1.05 µV with 0 codes changed, and segmented solves take 0.17–0.28 s. The regression tests compare both solvers at 40 µs (to 5 µV) and 4 µs slots. At 4 µs the chain never settles, and halving the maximum timestep alone moves samples by about 100 µV, so that test allows 25 µV, 1/32 LSB. They also force a one-pixel warm-up at 4 µs and require the self-check to escalate and still match.

### Speed

| Reference circuit | Monolithic | Segmented | Speed-up |
|---|---:|---:|---:|
| 10×10 | 2.1–2.9 s | 0.14–0.20 s | 13–15× |
| 20×20 | 33.3 s | 0.41 s | 81× |
| 32×32 | 251 s | 1.0 s | 250× |
| 64×64 | ≈ 1 h | 4.0 s | ≈ 900× |
| 128×128 | ≈ 18 h | 18.6 s | ≈ 3500× |

The 128×128 run solves 1,024 decks with a 390 MB peak Python footprint, mostly the stitched waveforms.

## Component circuit

Physical banks (`--channels K --partitioned`) were already independent solves. They now run in parallel, with bit-identical voltages:

| Components, random light | Sequential | Parallel | Parallel, with readout precharge |
|---|---:|---:|---:|
| 10×10, 5 banks | 16.0 s | 3.5 s | 6.6 s |
| 10×10, 10 banks | 12.7 s | 2.0 s | 2.6 s |
| 16×16, 16 banks | 47.7 s | 7.4 s | 12.5 s |

Time segmentation is **not** used for the component circuit, because its pixels are electrically coupled. All pixels share the buffered reset reference (TL081 + 100 Ω), and the global reset and track gates are driven through 33 Ω into every pixel's MOS gate capacitance. Each column line is loaded by the junction and overlap capacitance of every row's select switches. A 12-row, one-column bank was solved with half of its rows removed:

| Rows removed as | Warm-up rows | Max \|ΔV\| |
|---|---:|---:|
| Nothing left in their place | 1 / 2 / 3 | 3.2 / 2.5 / 1.9 mV |
| Row-switch and hold-capacitor stubs | 1 / 2 / 3 | 31 / 17 / 9 µV |

Without stubs the error is several LSB. With stubs it still does not converge to zero, because the shared reference and gate-line loading during exposure remain. An exact component frame therefore needs every pixel of a bank in one solve. A single-bank 10×10 component frame still takes about 2 minutes: one deck of 100 TL081 macromodels and 42,365 timepoints. The available exact speed-up is more physical banks, which is also a hardware decision (more ADC chains, shorter scan).

## Limits of the reference speed-up

With S pixels per segment and warm-up w, the total work is about N²·(S + w) plus a per-deck constant, spread over the CPU cores. The remaining floor has four parts:

- the exposure phase, which every deck re-solves (the whole first 16-pixel deck, exposure included, accepts about 1,600 timepoints);
- the idle scan before each window, which hold droop requires in absolute time (bounded by the 333 µs maximum step);
- about 35 ms of ngspice process start per deck;
- the core count.

At 128×128 these make the total grow slightly faster than N². Going further would need a solver-level change: a checkpoint of the exposure state reused by every window, or a reduced-order chain model. Both are outside SPICE batch mode and would change what is simulated.
