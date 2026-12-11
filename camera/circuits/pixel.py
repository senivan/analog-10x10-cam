import numpy as np
from PySpice.Spice.Netlist import SubCircuit

from camera.controller.timing import EDGE, START, pwl

ELECTRON = 1.602176634e-19
BOLTZMANN = 1.380649e-23
# Cjunction in the pixel subcircuit; it integrates together with Cintegration.
JUNCTION = 4e-12
# Independent random streams per noise mechanism, keyed with the seed.
SHOT, KTC, AMPLIFIER = 1, 2, 3
# Triangular kTC charge kick after the reset switch has opened.
KICK = 100e-9


def pixel() -> SubCircuit:
    cell = SubCircuit(
        "pixel",
        "pd",
        "vr",
        "rst",
        "refgate",
        "siggate",
        "sel",
        "br",
        "bs",
        ci="100p",
        ch="1n",
        rl="1e12",
        dark="2p",
        vos="100u",
    )
    cell.raw_spice = """
Dphoto 0 pd silicon
Cjunction pd 0 4p
Cintegration pd 0 {ci}
Rintegration pd 0 10T
Idark pd 0 {dark}
Ibias pd 0 0.2p
Sreset pd vr rst 0 gate
Bfollower buf 0 V=max(0.02,min(v(vdd)-0.02,v(pd)+vos))
Rout buf drive 50
"""
    for node, gate, bus in [("hr", "refgate", "br"), ("hs", "siggate", "bs")]:
        cell.raw_spice += f"""
S{node} drive {node} {gate} 0 gate
C{node} {node} 0 {{ch}}
R{node} {node} 0 {{rl}}
I{node} {node} 0 0.2p
E{node} source{node} 0 {node} 0 1
Rout{node} source{node} pin{node} 50
Sread{node} pin{node} {bus} sel 0 gate
"""
    return cell


def pixel_noise(cfg, times, light, capacitance, close):
    """Per-pixel noise: (constant shot current, kTC kick peak) arrays for
    :func:`noise_source`, indexed by row-major pixel.

    Shot noise: the integration capacitor sees only the charge collected
    between reset release (START) and signal capture (close). Its variance is
    q times the mean photo and dark charge, so each pixel gets a constant
    current over that window carrying a Gaussian charge of that variance.

    kTC: when the reset switch opens, its thermal noise leaves a charge of
    variance kTC on the node. A short charge kick right after the switch is off
    reproduces it. The reference hold samples while reset is still closed, so
    CDS in this design does not cancel it.

    Values for every pixel are drawn together from streams keyed only by the
    seed, so any subset deck (segmented solver) receives the same samples.
    """
    n = light.shape[1]
    ends = np.append(times[1:], np.inf)
    exposed = np.clip(np.minimum(ends, close) - np.maximum(times, START), 0, None)
    photo = exposed @ light * cfg.full_power * cfg.responsivity
    mean_charge = photo + cfg.dark * (close - START)
    shot = np.sqrt(ELECTRON * mean_charge)
    shot = shot * np.random.default_rng([cfg.seed, SHOT]).standard_normal(n)
    kelvin = cfg.temperature + 273.15
    ktc = np.sqrt(BOLTZMANN * kelvin * (capacitance + JUNCTION))
    ktc = ktc * np.random.default_rng([cfg.seed, KTC]).standard_normal(n)
    return shot / (close - START), 2 * ktc / KICK


def noise_source(current: float, peak: float, close: float) -> str:
    """PWL noise current drawn from the integration node."""
    released = START + EDGE
    return pwl(
        [
            (0.0, 0.0),
            (START, 0.0),
            (released, current),
            (released + KICK / 2, current + peak),
            (released + KICK, current),
            (close, current),
            (close + EDGE, 0.0),
        ]
    )


MODELS = """
.global vdd
.model gate SW(Ron=50 Roff=1e14 Vt=1.65 Vh=0.05)
.model silicon D(Is=1e-14 N=1.2)
"""
