from math import ceil, floor, sqrt

import numpy as np
from PySpice.Spice.Netlist import SubCircuit

from camera.circuits.pixel import AMPLIFIER, BOLTZMANN
from camera.sensor.config import Config

# Input voltage noise density of every reference amplifier (TL081 typical,
# the op amp of the component design), white within the simulated band.
NOISE_DENSITY = 18e-9
# Noise waveform grid. Linear interpolation shapes the white samples by
# sinc^4(f*step), an equivalent noise bandwidth of 1/(3*step) = 6.7 MHz,
# above the 4 MHz amplifier gain-bandwidth product.
NOISE_STEP = 50e-9
# Amplifier instances, in noise-stream order, with their non-inverting input.
AMPS = {
    "diff": "plus",
    "gain": "cds",
    "comp": "knee",
    "filter": "filt",
    "driver": "filtered",
    "bufr": "ref",
    "bufs": "bs",
}
# Random-stream key for resistor thermal noise (pixel.py holds 1 to 3).
RESISTOR = 4
# Resistors with simulated thermal noise, in noise-stream order. Rf is the
# selected PGA feedback arm; unselected arms sit behind an open switch.
RESISTORS = (
    "Rplus", "Rblack", "Rminus", "Rdiff", "Rg", "Rf", "Rcomp", "Rfilter", "Rcf", "Rcg",
)
# CDS subtractor arms. Unity-gain buffers isolate them from the 100 Ω bus
# source, so they can be small: Johnson noise sqrt(4kTR) sits ahead of the PGA
# and is 12.9 nV/√Hz at 10 kΩ, against 128.7 nV/√Hz for the former 1 MΩ arms.
CDS_ARM = "10k"
CDS_OHMS = 10e3
# Gain after the log compressor, referenced to black. The diode limits its
# output to about 0.5 V above black, 14 % of the ADC range; x5 restores most
# of the span (full light 2.4 V) with headroom for the colder, higher knee.
COMP_GAIN = 5
# ADC input protection: series resistor into Schottky clamps to ground and to
# the ADC reference, so the overdriven driver cannot exceed it by more than
# one Schottky drop.
ADC_SERIES = "1k"


def amplifier() -> SubCircuit:
    amp = SubCircuit("amp", "plus", "minus", "out")
    amp.raw_spice = """
* Dominant pole, 4 MHz GBW, 100k DC gain, 4 V/us slew, rail clamps
Bgm 0 pole I=max(-400u,min(400u,2.513m*(v(plus,minus)+20u)))
Rp pole 0 39.79meg
Cp pole 0 100p
Brails pole 0 I=(min(0,v(pole)-0.02)+max(0,v(pole)-v(vdd)+0.02))/2
Ebuf drive 0 pole 0 1
Rout drive out 10
"""
    return amp


def resistances(cfg: Config) -> dict[str, float]:
    """Ohms of each noisy resistor that carries signal in this configuration."""
    values = dict.fromkeys(("Rplus", "Rblack", "Rminus", "Rdiff"), CDS_OHMS)
    if cfg.gain != 1:
        values["Rg"] = 9950
        values["Rf"] = (cfg.gain - 1) * 10000 - 50
    if cfg.compressed:
        values["Rcomp"] = 10e3
        values["Rcf"] = (COMP_GAIN - 1) * 10e3
        values["Rcg"] = 10e3
    values["Rfilter"] = 9950
    return values


def densities(cfg: Config) -> dict[str, float]:
    """White voltage noise density (V/√Hz) of every simulated chain source."""
    kelvin = cfg.temperature + 273.15
    return dict.fromkeys(AMPS, NOISE_DENSITY) | {
        name: sqrt(4 * BOLTZMANN * kelvin * ohms)
        for name, ohms in resistances(cfg).items()
    }


def amplifier_noise(cfg: Config, origin: float, end: float, start: float, stop: float):
    """Readout-chain noise sources, as {name: PWL}: every amplifier's input
    noise and every signal resistor's thermal noise.

    Samples sit on one absolute grid from ``origin`` (readout start) to ``end``
    and come from a stream per source keyed by the seed, so a deck that covers
    only [start, stop] receives exactly the same waveform there. The readout
    chain is idle before ``origin``, so no noise is applied earlier.
    """
    count = round((end - origin) / NOISE_STEP) + 1
    first = max(0, floor((start - origin) / NOISE_STEP))
    last = min(count - 1, ceil((stop - origin) / NOISE_STEP))
    times = origin + np.arange(first, last + 1) * NOISE_STEP
    keys = {name: [AMPLIFIER, index] for index, name in enumerate(AMPS)}
    keys |= {name: [RESISTOR, index] for index, name in enumerate(RESISTORS)}
    sources = {}
    for name, density in densities(cfg).items():
        stream = np.random.default_rng([cfg.seed, *keys[name]])
        sigma = density / sqrt(2 * NOISE_STEP)
        values = sigma * stream.standard_normal(count)[first : last + 1]
        points = ["0 0"] + [f"{t:.12g} {v:.6g}" for t, v in zip(times, values)]
        lines = (" ".join(points[i : i + 8]) for i in range(0, len(points), 8))
        sources[name] = "PWL(" + "\n+ ".join(lines) + ")"
    return sources


def frontend(cfg: Config, noise: dict[str, str] | None = None) -> str:
    """Front-end netlist. ``noise`` maps amplifier names in AMPS to sources in
    series with that amplifier's + input, and resistor names in RESISTORS to
    sources in series with that resistor."""
    noise = noise or {}

    def amp(name, plus, minus, out):
        if name not in noise:
            return f"X{name} {plus} {minus} {out} amp\n"
        return (
            f"Vn{name} en{name} {plus} {noise[name]}\n"
            f"X{name} en{name} {minus} {out} amp\n"
        )

    def res(name, a, b, value, label=None):
        label = label or name
        if name not in noise:
            return f"{label} {a} {b} {value}\n"
        return f"{label} {a} rn{label} {value}\nVn{label} rn{label} {b} {noise[name]}\n"

    net = f"""
* Voltage-controlled channel for static mode and feedback selections
.subckt select a b control
Bchannel a b I=v(a,b)*(v(control)>1.65 ? 0.02 : 1e-14)
.ends select
Vblack black 0 {cfg.black}
Vnom nominal 0 {cfg.reset}
Vcds cg 0 {3.3 if cfg.cds else 0}
Vbypass bg 0 {0 if cfg.cds else 3.3}
Xref br ref cg select
Xnom nominal ref bg select
* Unity buffers: the selected reference and the signal bus drive the arms
* through ~0 ohm, so bus and selector-switch resistance cause no gain error.
{amp("bufr", "ref", "rb", "rb")}{amp("bufs", "bs", "sb", "sb")}\
{res("Rplus", "rb", "plus", CDS_ARM)}{res("Rblack", "plus", "black", CDS_ARM)}\
{res("Rminus", "sb", "minus", CDS_ARM)}{res("Rdiff", "cds", "minus", CDS_ARM)}\
{amp("diff", "plus", "minus", "cds")}{amp("gain", "cds", "fb", "pga")}Vmulti multi 0 {0 if cfg.gain == 1 else 3.3}
Xbottom bot black multi select
{res("Rg", "fb", "bot", 9950)}"""
    for gain in (1, 2, 4, 8, 16):
        # Include switch Ron in the feedback resistance.
        resistance = max(0.01, (gain - 1) * 10000 - 50)
        net += f"Vg{gain} g{gain} 0 {3.3 if cfg.gain==gain else 0}\n"
        arm = "Rf" if gain == cfg.gain else None
        net += res(arm, "pga", f"tap{gain}", resistance, f"Rf{gain}")
        net += f"Xf{gain} tap{gain} fb g{gain} select\n"
    return (
        net
        + f"""
.model comp D(Is=1n N=1.5)
.model clamp D(Is=110n N=1.35 Rs=.3 Cjo=13p Vj=.35 M=.33)
{res("Rcomp", "pga", "knee", "10k")}Dcomp knee black comp
{amp("comp", "knee", "cfb", "compbuf")}{res("Rcf", "compbuf", "cfb", f"{(COMP_GAIN - 1) * 10}k")}\
{res("Rcg", "cfb", "black", "10k")}Vlin lin 0 {0 if cfg.compressed else 3.3}
Vlog logsel 0 {3.3 if cfg.compressed else 0}
Xlin pga mode lin select
Xlog compbuf mode logsel select
{res("Rfilter", "mode", "filt", 9950)}Cfilter filt 0 {cfg.filter_tau/10000}
{amp("filter", "filt", "filtered", "filtered")}{amp("driver", "filtered", "driven", "driven")}Riso driven adc {ADC_SERIES}
Vclamp vclamp 0 {cfg.adc_range}
Dhigh adc vclamp clamp
Dlow 0 adc clamp
Cadc adc 0 20p
Radc adc 0 10meg
"""
    )
