from dataclasses import replace
import json

import numpy as np
import pytest
from PIL import Image

from camera.adc.ideal import quantize
from camera.circuits.frontend import COMP_GAIN
from camera.controller.timing import START, Timing
from camera.optics.scenes import frames, scene
from camera.sensor.config import Config
from camera.simulation.acquire import acquire, build
from experiments.run import ac_bench, cutoff


@pytest.fixture
def single(tmp_path):
    cfg = Config(rows=1, cols=1, leakage=1e9, slot=0.001)
    return cfg, acquire(cfg, frames("uniform", cfg), tmp_path / "pixel.cir")


def test_integrator_storage(single):
    cfg, r = single
    t = r.traces["time"]
    at = lambda node, t0: np.interp(t0, t, r.traces[node])
    swing = cfg.full_power * cfg.responsivity * cfg.exposure / (cfg.cint + 4e-12)
    # 1 mV budget includes deterministic dark, bias and off-state current.
    assert at("pd0", START) - at("pd0", START + cfg.exposure) == pytest.approx(
        swing, abs=0.001
    )
    # RC acquisition at one time constant following the 1.7 V gate crossing.
    switch_on = 5e-6 + 20e-9 * 1.7 / 3.3
    initial = at("x0.hr", 5e-6)
    target = at("pd0", 5e-6) + 100e-6
    assert at("x0.hr", switch_on + 100e-9) == pytest.approx(
        target + (initial - target) * np.exp(-1), abs=0.04
    )
    begin = START + cfg.exposure + 50e-9
    dt = r.samples.item() - begin
    v0 = at("x0.hs", begin)
    expected = v0 * (-np.expm1(-dt / (cfg.leakage * cfg.hold)))
    assert v0 - at("x0.hs", begin + dt) == pytest.approx(expected, abs=2e-6)


@pytest.mark.parametrize("gain", [1, 2, 4, 8, 16])
def test_amplifiers(tmp_path, gain):
    cfg = Config(gain=gain)
    d = ac_bench(cfg, tmp_path / "ac.cir")
    f = d["frequency"].real
    pga = abs(d["pga"] / d["cds"])
    assert abs(d["cds"][0]) == pytest.approx(1, rel=0.001)
    assert pga[0] == pytest.approx(gain, rel=0.001)
    assert cutoff(f, pga) == pytest.approx(4e6 / gain, rel=0.02)
    assert cutoff(f, abs(d["adc"] / d["pga"])) == pytest.approx(
        1 / (2 * np.pi * cfg.filter_tau), rel=0.02
    )


@pytest.mark.parametrize("size", [2, 10])
def test_scan_and_adc_provenance(tmp_path, size):
    cfg = Config(rows=size, cols=size)
    inputs = frames("checkerboard", cfg)
    r = acquire(cfg, inputs, tmp_path / "camera.cir")
    expected = cfg.black + inputs[0][
        1
    ] * cfg.full_power * cfg.responsivity * cfg.exposure / (cfg.cint + 4e-12)
    np.testing.assert_allclose(r.volts, expected, atol=0.001)
    sampled = np.interp(r.samples, r.traces["time"], r.traces["adc"])
    np.testing.assert_array_equal(
        r.codes.ravel(), quantize(sampled, cfg.bits, cfg.adc_range)
    )


def test_global_shutter_and_cds(tmp_path):
    cfg = Config(rows=2, cols=2)
    static = frames("horizontal", cfg)
    changed = static + [(START + cfg.exposure + 100e-9, 1 - static[0][1])]
    a = acquire(cfg, static, tmp_path / "static.cir")
    b = acquire(cfg, changed, tmp_path / "changed.cir")
    np.testing.assert_allclose(a.volts, b.volts, atol=cfg.adc_range / 4096 / 4)
    shifted = replace(cfg, reset_offset=-0.05)
    c = acquire(shifted, static, tmp_path / "cds.cir")
    d = acquire(replace(shifted, cds=False), static, tmp_path / "nom.cir")
    np.testing.assert_allclose(a.volts, c.volts, atol=0.0005)
    np.testing.assert_allclose(d.volts - c.volts, 0.05, atol=0.001)


@pytest.mark.parametrize("bits", [8, 10, 12])
def test_adc(bits):
    span = 3.3
    lsb = span / 2**bits
    v = np.array([-1, 0, 0.99 * lsb, 1.01 * lsb, span, 4])
    assert quantize(v, bits, span).tolist() == [0, 0, 0, 1, 2**bits - 1, 2**bits - 1]


def test_optics(tmp_path):
    name = tmp_path / "input.png"
    Image.fromarray(np.array([[[128, 128, 128], [255, 0, 0]]], dtype=np.uint8)).save(
        name
    )
    np.testing.assert_allclose(scene(str(name), (1, 2)), [[0.21586, 0.2126]], atol=1e-5)
    assert len(frames("moving", Config())) == 5


def test_gain_and_compressor_limits(tmp_path):
    cfg = Config(rows=1, cols=1, gain=8)
    seq = frames("uniform", cfg)
    linear = acquire(cfg, seq, tmp_path / "saturated.cir")
    compressed = acquire(
        replace(cfg, compressed=True), seq, tmp_path / "compression.cir"
    )
    # The driver overdrives towards 5 V; the Schottky clamp holds the ADC
    # input within one forward drop of the 3.3 V reference.
    assert cfg.adc_range < linear.volts.item() < cfg.adc_range + 0.45
    assert linear.codes.item() == 4095
    # Diode knee 0.3-0.7 V above black, scaled by the post-compressor gain.
    knee = (compressed.volts.item() - cfg.black) / COMP_GAIN
    assert 0.3 < knee < 0.7 and compressed.volts.item() < cfg.adc_range


def test_moving_exposure(tmp_path):
    cfg = Config(rows=2, cols=5)
    seq = frames("moving", cfg)
    r = acquire(cfg, seq, tmp_path / "motion.cir")
    # Four equal exposure intervals. The fifth position arrives at shutter closure.
    mean = np.mean([frame for _, frame in seq[:4]], axis=0)
    swing = cfg.full_power * cfg.responsivity * cfg.exposure / (cfg.cint + 4e-12)
    np.testing.assert_allclose(r.volts, cfg.black + swing * mean, atol=0.001)


@pytest.mark.parametrize("slot", [40e-6, 4e-6])
def test_segmented_matches_monolithic(tmp_path, slot):
    # Random light maximizes pixel-to-pixel steps; at 4 us the chain does not
    # settle within a slot, so warm-up must carry several pixels of memory.
    cfg = Config(slot=slot, tolerance=0.02, probe_row=6, probe_col=3)
    light = np.random.default_rng(3).uniform(0, 1, (cfg.rows, cfg.cols))
    seq = [(0.0, light)]
    mono = acquire(replace(cfg, solver="monolithic"), seq, tmp_path / "m.cir")
    seg = acquire(replace(cfg, solver="segmented"), seq, tmp_path / "s.cir")
    assert seg.diagnostics["solver"] == "segmented"
    assert seg.diagnostics["segments"] > 1
    assert seg.diagnostics["max_overlap_error_V"] <= seg.diagnostics["tolerance_V"]
    # At 4 us the chain never settles. Halving a 10 ns maximum step still moves
    # samples by ~100 uV there, so two time discretizations agreeing within
    # 1/32 LSB is the meaningful bound; at 40 us they agree to 5 uV.
    atol = 5e-6 if slot >= 40e-6 else 25e-6
    np.testing.assert_allclose(seg.volts, mono.volts, atol=atol, rtol=0)
    np.testing.assert_array_equal(seg.samples, mono.samples)
    sampled = np.interp(seg.samples, seg.traces["time"], seg.traces["adc"])
    np.testing.assert_array_equal(
        seg.codes.ravel(), quantize(sampled, cfg.bits, cfg.adc_range)
    )
    assert set(seg.traces) == set(mono.traces)
    # Probe nodes are stitched from another deck. Compare them at the scan
    # apertures, away from 100 ns hold-acquisition edges where the two
    # adaptive grids resolve the same RC charge at different points.
    for node in ("pd63", "x63.hr", "x63.hs"):
        at = lambda r: np.interp(r.samples, r.traces["time"], r.traces[node])
        np.testing.assert_allclose(at(seg), at(mono), atol=5e-6, rtol=0)
    manifest = json.loads((tmp_path / "s.segments.json").read_text())
    assert sum(s["last"] - s["first"] + 1 for s in manifest) == cfg.rows * cfg.cols
    assert (tmp_path / "m.cir").read_text() == (tmp_path / "s.cir").read_text()


def test_segment_warmup_escalates(tmp_path, monkeypatch):
    # Start with a single warm-up pixel at a 4 us slot. The overlap check must
    # detect the unsettled chain and re-solve with longer history.
    import camera.simulation.acquire as module

    monkeypatch.setattr(module, "warmup", lambda cfg: 1)
    cfg = Config(rows=4, cols=8, slot=4e-6, segment=8, solver="segmented")
    seq = [(0.0, np.random.default_rng(1).uniform(0, 1, (cfg.rows, cfg.cols)))]
    seg = acquire(cfg, seq, tmp_path / "s.cir")
    mono = acquire(replace(cfg, solver="monolithic"), seq, tmp_path / "m.cir")
    assert seg.diagnostics["decks_solved"] > seg.diagnostics["segments"]
    assert seg.diagnostics["max_overlap_error_V"] <= seg.diagnostics["tolerance_V"]
    np.testing.assert_allclose(seg.volts, mono.volts, atol=5e-5, rtol=0)


def test_segment_deck_contents():
    cfg = Config(rows=4, cols=4)
    timing = Timing(cfg.exposure, cfg.slot, 16)
    seq = frames("checkerboard", cfg)
    full = build(cfg, seq, timing)
    part = build(cfg, seq, timing, range(5, 9), timing.read + 9 * cfg.slot)
    assert "Vidle" not in full and "Vidle" in part
    assert [f"Iphoto{i} " in part for i in range(16)] == [5 <= i < 9 for i in range(16)]
    assert "v(pd0)" in full and "v(pd0)" not in part and "v(adc)" in part
    with pytest.raises(ValueError):
        Config(model="components", solver="segmented")
    with pytest.raises(ValueError):
        Config(solver="fast")


def test_noise_sources_are_opt_in_and_per_pixel():
    cfg = Config(rows=4, cols=4)
    timing = Timing(cfg.exposure, cfg.slot, 16)
    seq = frames("checkerboard", cfg)
    quiet = build(cfg, seq, timing)
    assert "Inoise" not in quiet and " en" not in quiet and "Vndiff" not in quiet
    noisy = replace(cfg, noise=True)
    full = build(noisy, seq, timing)
    part = build(noisy, seq, timing, range(5, 9), timing.read + 9 * cfg.slot)
    for name in ("diff", "gain", "comp", "filter", "driver"):
        assert f"Vn{name} en{name} " in full and f"X{name} en{name} " in full
    # A subset deck carries the same pixel noise as the full deck.
    lines = lambda deck: {l for l in deck.splitlines() if l.startswith("Inoise")}
    assert lines(part) == {l for l in lines(full) if l.split()[0][6:] in "5678"}
    assert len(lines(part)) == 4
    # Its amplifier noise is the full waveform's samples over its window.
    joined = lambda deck: deck.replace("\n+ ", " ")
    window = joined(part).split("Vndiff ")[1].split(")")[0].split()[5:-1]
    assert " ".join(window) in joined(full)
    assert build(replace(noisy, seed=11), seq, timing) != full
    with pytest.raises(ValueError):
        Config(model="components", noise=True)


def test_pixel_noise_statistics():
    from camera.circuits.pixel import BOLTZMANN, ELECTRON, JUNCTION, KICK
    from camera.circuits.pixel import pixel_noise

    cfg = Config(rows=100, cols=100, noise=True)
    timing = Timing(cfg.exposure, cfg.slot, 1)
    light = np.full((1, 10000), 0.5)
    caps = np.full(10000, cfg.cint)
    current, peak = pixel_noise(cfg, np.array([0.0]), light, caps, timing.close)
    charge = (0.5 * cfg.full_power * cfg.responsivity + cfg.dark) * cfg.exposure
    assert np.std(current * cfg.exposure) == pytest.approx(
        np.sqrt(ELECTRON * charge), rel=0.03
    )
    kelvin = cfg.temperature + 273.15
    assert np.std(peak * KICK / 2) == pytest.approx(
        np.sqrt(BOLTZMANN * kelvin * (cfg.cint + JUNCTION)), rel=0.03
    )
    # Independent streams: shot and kTC samples are uncorrelated.
    assert abs(np.corrcoef(current, peak)[0, 1]) < 0.05


def test_noisy_capture_is_deterministic_per_seed(tmp_path):
    cfg = Config(rows=2, cols=2, noise=True, gain=16)
    seq = [(0.0, np.full((2, 2), 0.05))]
    a = acquire(cfg, seq, tmp_path / "a.cir")
    b = acquire(cfg, seq, tmp_path / "b.cir")
    c = acquire(replace(cfg, seed=11), seq, tmp_path / "c.cir")
    quiet = acquire(replace(cfg, noise=False), seq, tmp_path / "q.cir")
    np.testing.assert_array_equal(a.volts, b.volts)
    assert np.all(a.volts != c.volts)
    # Gain 16: a few hundred microvolts RMS, far below the signal.
    deviation = np.concatenate([a.volts - quiet.volts, c.volts - quiet.volts])
    assert 20e-6 < np.sqrt(np.mean(deviation**2)) < 2e-3


def test_segmented_matches_monolithic_with_noise(tmp_path):
    # Short slots keep the monolithic noise grid small and leave the chain
    # unsettled between pixels, so warm-up must carry noise history too.
    cfg = Config(
        rows=4, cols=8, slot=4e-6, segment=8, noise=True, probe_row=2, probe_col=5
    )
    seq = [(0.0, np.random.default_rng(5).uniform(0, 1, (cfg.rows, cfg.cols)))]
    mono = acquire(replace(cfg, solver="monolithic"), seq, tmp_path / "m.cir")
    seg = acquire(replace(cfg, solver="segmented"), seq, tmp_path / "s.cir")
    assert seg.diagnostics["segments"] == 4
    assert seg.diagnostics["max_overlap_error_V"] <= seg.diagnostics["tolerance_V"]
    # Unsettled 4 us chain: see test_segmented_matches_monolithic.
    np.testing.assert_allclose(seg.volts, mono.volts, atol=25e-6, rtol=0)
    for node in ("pd21", "x21.hr", "x21.hs"):
        at = lambda r: np.interp(r.samples, r.traces["time"], r.traces[node])
        np.testing.assert_allclose(at(seg), at(mono), atol=5e-6, rtol=0)
    quiet = acquire(replace(cfg, noise=False, solver="monolithic"), seq, tmp_path / "q.cir")
    assert np.abs(mono.volts - quiet.volts).max() > 10e-6


def test_divider(tmp_path):
    from camera.simulation.backend import simulate

    result = simulate(
        "2 V divider\nV1 supply 0 2\nR1 supply out 1k\nR2 out 0 1k\n.save v(out)\n.op\n.end\n",
        tmp_path / "divider.cir",
    )
    assert result["out"].item() == pytest.approx(1)
