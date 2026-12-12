# Simulated camera measurements

Run `python -m experiments.run` from the repository root to reproduce these sweeps. Each table in the output directory has a PNG plot with the same stem. The decks record model parameters, stimuli, temperature, timing and saved nodes. All values below are model results unless identified as analytical predictions. [Numerical summary](../results/characterization/summary.txt) · [SPICE decks](../results/characterization/decks)

![Four 10×10 acquisitions on a common ADC scale](../results/characterization/12_frames.png)

| Experiment | Observation |
|---|---|
| 1. Integration time | At full optical power, the 100 pF pixel cathode falls from 3 V to 2.8053 V at 1 ms and 1.0527 V at 10 ms. The ideal constant-current predictions are 2.8053 V and 1.0529 V. [Time sweep](../results/characterization/01_03_04_integration.csv) |
| 2. Incident power | At 10 ms the ADC input rises from 0.10030 V in darkness to 2.04707 V at 45 nW. The endpoint slope is 43.26 mV/nW. The predicted slope is 43.27 mV/nW. [Power sweep](../results/characterization/02_power_compression.csv) |
| 3. Exposure linearity and saturation | The ADC node reaches 3.0206 V at 15 ms, then only 3.0781 V at 25 ms. The integration follower has run out of low-side swing. At 1 s the reset memory's extra hold time also reduces the reported difference. [Exposure plot](../results/characterization/01_03_04_integration.png) |
| 4. Integration capacitor | At 1 ms, ADC voltages for 50, 100 and 220 pF are about 0.475, 0.295 and 0.190 V. Adding capacitance trades sensitivity for exposure headroom. At 10 ms the 50 pF pixel is already saturated. [Capacitance sweep](../results/characterization/01_03_04_integration.csv) |
| 5. Storage leakage | The exposed hold starts near 2.51 V at quarter light. Over 9.005 ms it loses about 216 mV with 100 MΩ leakage and 24 μV with 1 TΩ. The 1 TΩ RC-only prediction is about 23 μV. Bias and off-switch currents remain in the circuit. [Storage sweep](../results/characterization/05_storage.csv) |
| 6. Multiplexer | On the last bright-to-dark transition of a 2×2 scan, the signal bus settles to within 1 mV of its aperture voltage about 30 ns after select begins. A 3 ns bus RC plus the control threshold delay explains this scale. The complete chain needs much longer. [Readout sweep](../results/characterization/06_09_readout.csv) |
| 7. PGA | Measured low-frequency gains are 0.99999, 1.99996, 3.99984, 7.99936 and 15.99744 V/V. Bandwidth falls from 3.99 MHz at unity to 249.6 kHz at 16×. The bright end of the 8× image drives the ADC driver to about 4.98 V, above the ADC limit. The Schottky clamp holds the ADC input at 3.629 V and the code at 4095. [Gain and bandwidth](../results/characterization/07_gain.csv) |
| 8. CDS | At quarter light, a 100 mV sweep of the common reset offset changes the output by 99.981 mV with the nominal reference and about 0.5 μV with CDS. This experiment injects a known deterministic offset. [CDS sweep](../results/characterization/08_cds.csv) |
| 9. Filter | At τ = 2 μs, the measured cutoff is 79.44 kHz and equivalent noise bandwidth is 120.7 kHz. At τ = 5 μs the bandwidth falls to 49.4 kHz. The longer filter still leaves about 1.60 mV of bright-to-dark error at a 40 μs slot. Equivalent noise bandwidth is the integral of normalized squared gain, not a noise amplitude. [Bandwidth](../results/characterization/09_noise_bandwidth.csv) · [Settling](../results/characterization/06_09_readout.png) |
| 10. ADC | For 32 simulated gradient voltages, midpoint reconstruction gives RMS errors of 3.723, 0.949 and 0.245 mV at 8, 10 and 12 bits. The unclipped theoretical maximum errors are 6.445, 1.611 and 0.403 mV. [Quantization errors](../results/characterization/10_adc.csv) |
| 11. Global shutter | Inverting every optical input 1 μs after signal capture changes none of the four ADC codes. The sampled voltage changes are below solver resolution for this comparison. A separate regression moves a bright object during exposure and checks the time-weighted signal across both rows. [Post-shutter comparison](../results/characterization/11_shutter.csv) |
| 12. Images | Four full-array simulations acquire the same gradient at 3 or 10 ms and 1×, 4× or 8×. At 8× and 10 ms bright columns reach code 4095. Every matrix uses the corresponding ADC node trace. The file-input example also acquires an sRGB test card. [Image sweep](../results/characterization/12_images.csv) · [Test card and acquisition](../results/test_card) |
| 13. Noise | With `noise=True`, a uniform mid-scale field at 16× gives 455 μV RMS at the ADC with τ = 0.5 μs (ENBW 436 kHz) and 285 μV with τ = 5 μs (49.4 kHz). That is 0.56 and 0.35 of a 12-bit LSB. At 1× the noise is 62–71 μV and the codes do not move. Measured noise is 2–4 % below an independent AC prediction. Resistor noise is included; with the former 1 MΩ CDS arms it was 1.26 mV at 16× and τ = 2 μs. [Noise sweep](../results/characterization/13_noise_detail.csv) · [Plot](../results/characterization/13_noise.png) · [Details](#noise-and-the-anti-noise-filter) |

## Noise and the anti-noise filter

Run `python -m experiments.run results/characterization --noise-only` (about 7 minutes on a 14-core M3 Max), or capture any scene with `python -m camera.cli --noise`. Noise is off by default. With it off, decks hold no noise sources. When noise was introduced, noise-off decks were checked byte-identical to the earlier decks: a full 10×10 deck, a segment deck, the front-end AC benches and a component deck.

### What is simulated

| Source | Where | Model |
|---|---|---|
| Photodiode shot noise | Each integration node | Gaussian charge with variance q·∫(I<sub>photo</sub> + I<sub>dark</sub>) dt over the exposure window, delivered as a constant current from reset release to signal capture |
| kTC reset noise | Each integration node | Gaussian charge of variance kT·(C<sub>int</sub> + 4 pF), at the pixel's own capacitor tolerance and `temperature`, delivered as a 100 ns kick just after the reset switch opens |
| Amplifier input voltage noise | Series source at the + input of every `amp` instance (bus buffers, diff, gain, comp, filter, driver) | White, 18 nV/√Hz (TL081 typical), on a 50 ns grid with linear interpolation (noise bandwidth of the source itself 1/(3·50 ns) = 6.7 MHz, above the 4 MHz GBW), applied over the readout only |
| Resistor thermal (Johnson) noise | Series source in every signal-path resistor: the four CDS arms, the active PGA arms, the compression resistor and the filter resistor | White, √(4kTR) at `temperature`, on the same 50 ns grid, over the readout only |

All values come from numpy streams keyed by `(seed, mechanism, pixel, amplifier or resistor)` and are independent of the capacitor-tolerance draw. The shot and kTC charges matter only through what the hold capacitors capture, so injecting them as currents with the right integrated charge is exact for the sample and adds only two breakpoints per deck (the kick's peak and end).

The reference hold tracks while the reset switch is still closed (it opens at START − 1 μs, reset releases at START). So kTC appears in the signal sample but not in the reference, and **CDS in this design does not cancel kTC noise**. It still cancels reset-level offsets, as in experiment 8.

### Results

10×10 uniform field, `tolerance=0`, 10 seeds per point, 40 μs slot, 10 ms exposure, 12-bit ADC (LSB 806 μV). The light level is set from a noise-free frame so the ADC input sits at the centre of code bin 2048 (1.65 V). Temporal RMS is each pixel's standard deviation over the 10 frames. Spatial RMS is the standard deviation across pixels within a frame, leaving out the first pixel read. The prediction adds the analytic shot and kTC charge, times the gain, to every amplifier's and resistor's noise. Each of those is integrated through its own AC transfer function to the ADC node, including the sinc⁴ grid shaping. An ngspice `.noise` analysis of the front end, which includes resistor noise on its own, agrees with the resistor part of the prediction within 0.1 %. With 1,000 samples per point, the statistical uncertainty of a measured RMS is about 2 %. Every τ and gain point reuses seeds 1–10, so all rows share the same shot, kTC, amplifier and resistor realizations. Differences between τ points are therefore measured with common random numbers, but the rows are not independent confirmations. The steady 3–4 % low reading against the prediction is one realization, repeated.

| Gain | τ | Cutoff | ENBW | Temporal | Spatial | Predicted | Temporal / LSB | Codes, temporal / spatial | First-pixel offset |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1× | 0.5 μs | 313 kHz | 436 kHz | 70.9 μV | 70.7 μV | 73.1 μV | 0.088 | 0 / 0 | −8 μV |
| 1× | 1 μs | 158 kHz | 233 kHz | 66.5 μV | 66.3 μV | 69.2 μV | 0.083 | 0 / 0 | −7 μV |
| 1× | 2 μs | 79.4 kHz | 121 kHz | 63.8 μV | 63.7 μV | 66.8 μV | 0.079 | 0 / 0 | −3 μV |
| 1× | 5 μs | 31.8 kHz | 49.4 kHz | 62.3 μV | 62.2 μV | 65.1 μV | 0.077 | 0 / 0 | −1362 μV |
| 16× | 0.5 μs | 313 kHz | 436 kHz | 454.8 μV | 454.9 μV | 468.5 μV | 0.56 | 0.62 / 0.62 | −66 μV |
| 16× | 1 μs | 158 kHz | 233 kHz | 396.6 μV | 398.2 μV | 411.2 μV | 0.49 | 0.55 / 0.56 | −39 μV |
| 16× | 2 μs | 79.4 kHz | 121 kHz | 340.5 μV | 342.4 μV | 352.8 μV | 0.42 | 0.48 / 0.49 | −18 μV |
| 16× | 5 μs | 31.8 kHz | 49.4 kHz | 284.9 μV | 286.9 μV | 291.5 μV | 0.35 | 0.40 / 0.40 | −1637 μV |

Predicted contributions at the ADC, τ = 2 μs ([all points](../results/characterization/13_noise_detail.csv)):

| Gain | Shot | kTC | Bus buffers (2) | CDS amp | PGA amp | CDS resistors (4) | PGA and filter resistors | Filter buffer | ADC driver |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1× | 48.9 μV | 6.3 μV | 8.7 μV | 12.4 μV | 6.2 μV | 8.8 μV | 4.5 μV | 27.1 μV | 30.5 μV |
| 16× | 195.4 μV | 101.0 μV | 124.9 μV | 176.7 μV | 88.5 μV | 126.4 μV | 61.3 μV | 27.1 μV | 30.5 μV |

### CDS resistors: 1 MΩ before, 10 kΩ with bus buffers after

The CDS difference amplifier first used four unbuffered 1 MΩ arms, which kept the 100 Ω bus source from loading the held voltages. Once resistor noise was simulated, those arms turned out to be the dominant noise source of the camera. Each has 129 nV/√Hz, and the noise sits ahead of the PGA, so it is multiplied by the gain. The arms are now 10 kΩ, the same value as the PGA and filter resistors. Two unity-gain buffers (one after the CDS/bypass selector, one on the signal bus) drive them, so neither the bus source nor the 50 Ω selector switch causes a gain error. Same 10×10 field, seeds and analysis, at τ = 2 μs:

| | Gain | Temporal | Predicted | CDS resistors | Bus buffers | Temporal / LSB | Codes, temporal |
|---|---|---:|---:|---:|---:|---:|---:|
| 1 MΩ, no buffers | 1× | 105.5 μV | 112.2 μV | 88.5 μV | — | 0.13 | 0 |
| 10 kΩ, buffered | 1× | 67.3 μV | 70.1 μV | 8.8 μV | 8.8 μV | 0.083 | 0 |
| 1 MΩ, no buffers | 16× | 1255.6 μV | 1300.7 μV | 1264.3 μV | — | 1.56 | 1.59 |
| 10 kΩ, buffered | 16× | 341.2 μV | 353.5 μV | 126.4 μV | 124.9 μV | 0.42 | 0.48 |

This comparison was measured before the ADC input clamp was added, which lowers the 1× figures by about 3 μV (see the main table).

- At 16× the total noise falls 3.7×, from 1.6 to 0.48 codes RMS. At 1× it falls from 106 to 67 μV, already below a third of an LSB, so codes at a bin centre do not change either way.
- The CDS resistors fall exactly tenfold, as √R predicts. They are no longer the largest source. The two new buffers add about as much (125 μV at 16×) as the four resistors they made possible. A lower-noise buffer amplifier, or a single buffer on the signal bus with a selected reference that is already low-impedance, would trim the remaining 125 μV.
- Gain and bandwidth (experiment 7) are unchanged to 0.01 %. The ADC voltages of experiments 1–4 move by up to 1 mV, because the buffered arms no longer load the bus. The 32-sample ADC reconstruction errors of experiment 10 move by up to 0.02 mV.
- Experiment 9's unsettled residuals changed for a different reason: the breakpoint clock now added to decks whose chain does not settle within a slot (see Limits). The τ = 5 μs residual at 40 μs went from 1.33 to 1.58 mV, and the 2 μs-slot residual from 833 to 863 mV. These are the better-resolved values. Settled cases did not move.
- The bypass-mode gain error from a 100 mV reset sweep improves from 0.018 % to 0.007 %, because the selector switch no longer sits in series with a resistive arm. The CDS residual moves from 2.6 to 1.5 μV.
- The 1 MΩ figure here is a simulation, which replaces the earlier analytic estimate of about 1.4 mV RMS.

What this shows about the filter:

- **The filter limits only the noise generated ahead of it.** Of these sources, that is the bus buffers, the CDS and PGA amplifiers and the CDS and PGA resistors. At 16× their combined contribution falls from 412 μV to 187 μV as the ENBW falls ninefold, from 436 to 49.4 kHz. That is a factor 2.2 rather than 3. At short τ the PGA's own 250 kHz bandwidth at 16× already limits the band.
- **Shot and kTC noise are frozen onto the hold capacitors before readout.** The filter cannot reduce them. At 16× they set a floor of 220 μV, so the total falls only 37 %, from 455 to 285 μV.
- **The filter buffer and ADC driver sit after the RC.** Their noise reaches the ADC over the 4 MHz amplifier bandwidth, trimmed slightly by the 1 kΩ ADC series resistor and clamp capacitance: 41 μV combined, at every τ and gain. At 1× this floor plus shot noise is nearly everything, and the filter moves the total by only 12 %, from 70.9 to 62.3 μV. A filter that limits this noise would need its pole at the ADC input (for example the 1 kΩ series resistor and ADC capacitance), after the last active stage.
- **In ADC codes, the camera is quantization-limited at 1×.** At 0.08–0.09 LSB RMS, a level at a bin centre never changes code. At 16×, noise of 0.35–0.56 LSB moves 0.40–0.62 codes RMS. Code RMS depends on where the level falls within a bin: placed at a bin edge, the same noise gives about 0.5 code even at 1×.
- **Longer τ costs settling.** At τ = 5 μs the first pixel read is 1.4–1.6 mV low (1.7–2.0 LSB), because it settles from the idle chain within one 40 μs slot. Experiment 9 shows the same limit on bright-to-dark steps. At this slot, τ = 2 μs keeps settling errors below 35 μV, while τ = 5 μs buys only 16 % less noise at 16×.
- Temporal and spatial RMS agree within 1 %. The injected noise is independent from pixel to pixel and from seed to seed, and with `tolerance=0` there is no fixed-pattern component.

### Segmented solver with noise

Noise samples are drawn for every pixel and amplifier from streams keyed only by the seed. A segment deck therefore receives exactly the samples the monolithic deck would. Pixel sources are indexed by pixel. Amplifier waveforms are slices of one absolute-time grid, emitted only over the deck's own pixel slots, from its first warm-up pixel onward. So `solver=segmented` (and `auto`) stays valid with noise on:

| 10×10, half light, gain 1, noise on (amplifier sources only, before resistor noise) | Monolithic | Segmented |
|---|---:|---:|
| Wall time | 117 s | 5.2 s (7 decks in parallel) |
| Max \|ΔV\| at ADC apertures | — | 0.5 nV |
| Largest segment overlap error | — | 0.9 nV |

The regression test `test_segmented_matches_monolithic_with_noise` checks a 4×8 array at a 4 μs slot (unsettled chain) to 25 μV, 1/32 LSB, at the apertures and to 5 μV at the probe nodes. At that slot halving the maximum timestep alone moves samples by about 100 μV, so the bound is set by time discretization, not by segmentation. Other tests check that subset decks carry the same noise lines as the full deck, that the same seed reproduces the same volts, and that a new seed changes them.

ngspice's built-in `trnoise` sources were rejected. They draw from one global random number generator in the order the sources are evaluated. In ngspice 47, adding a second `trnoise` source changed every sample of the first one under the same `.options seed`. A segment deck holds a different set of sources, so it would receive different noise, and per-pixel noise would not be reproducible. A `trnoise` step short enough for the amplifiers would also force 50 ns steps through the whole 10 ms exposure.

### Limits

- Resistor noise covers the signal-path resistors only. The amplifier macromodel's internal resistors, the 1 kΩ ADC series resistor and the 10 MΩ ADC input resistor are noiseless. An ngspice `.noise` run shows the latter two would add about 8 μV at the ADC, at any gain, mostly as kT/C on the 20 pF ADC input.
- Amplifier noise is white, with no 1/f component. It is band-limited at about 6.7 MHz by the 50 ns grid. Hold-capacitor kTC (about 2 μV on 1 nF), switch and ADC noise are not simulated.
- `seed` also draws the capacitor tolerances. With `tolerance > 0`, changing the seed to get a new noise frame also changes the fixed pattern.
- Each noisy frame carries about 10 MB of noise waveforms, so the experiment does not keep its noisy decks. They are reproducible from the seed.
- Noise-off decks used to under-resolve settling when the chain does not settle within a slot. At τ = 5 μs and a 40 μs slot, every pixel was off by up to 1.16 mV against a 0.1 μs-step reference. Such decks now carry a breakpoint clock every slot/20 over the readout. It brings them within 6 μV of the reference and in line with the noisy decks, whose 50 ns noise grid already resolved the settling. Settled configurations, including the default τ = 2 μs at 40 μs, are unchanged.

## Compressed acquisition

Compressed mode amplifies the diode knee ×5 about black, so it uses most of the ADC range. At 27 °C and 10 ms, the linear and compressed modes give 0.295 and 1.068 V at 4.5 nW, 0.587 and 1.925 V at 11.25 nW, and 2.047 and 2.410 V at 45 nW. Before the ×5 stage, compressed full light reached only 0.562 V, 14 % of the range. The 11–45 nW interval illustrates operation above the knee. At full light the compressed output falls from 2.727 V at 0 °C to 2.138 V at 50 °C, an average slope of about −11.8 mV/°C (the diode's −2.36 mV/°C times five). The coldest case stays 0.57 V below the ADC limit. The SPICE diode temperature law drives this effect. Dark and bias current sources remain fixed. Compression gives small bright-end voltage increments and makes uncalibrated brightness estimates temperature dependent. [Transfer curves](../results/characterization/02_power_compression.png)

## Electrical checks and tolerances

Run `python -m pytest -q`. The tests exercise actual ngspice decks, including the divider, one pixel, 2×2 and 10×10 scans, and all five amplifier configurations.

- The integration and array comparisons allow 1 mV absolute error for the dark, bias, lag, loading and offset terms missing from ideal charge integration. The raw-code provenance check requires exact integer equality.
- The storage test samples one nominal acquisition time constant after the reset-reference gate crosses its on threshold. Its 40 mV allowance on a multi-volt step includes interpolation across the switch edge. The long-hold test compares the measured loss to an RC exponential with a 2 μV allowance for bias and off-state current.
- Midband gain tolerance is 0.1% and cutoff tolerance is 2%. The latter covers finite loop gain, downstream poles, load resistance and interpolation between logarithmically spaced AC points.
- The shutter isolation check allows one quarter of a 12-bit LSB. Separate tests check ADC bin edges and clipping exactly. The CDS test allows 0.5 mV for residual correlated offset and 1 mV for bypass gain error.
- Tests also exercise input gamma decoding, moving illumination, analog saturation and compression. A failing shared-interface run is retried with batch ngspice. Truncated transients fail before reconstruction.

For the full 10×10 file-input test card, a separate batch run of the saved deck reproduced all 100 shared-library ADC voltages exactly on this host. Reducing both reltol and vntol by a factor of ten changed the sampled voltages by at most 8.97 μV, with a 2.39 μV RMS difference. This is a numerical sensitivity check for that scene and operating point.
