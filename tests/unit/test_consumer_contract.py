"""Behavior required by independent calculator and I/O consumers."""

from pathlib import Path
import shutil

import numpy as np
import pytest
from ase import Atoms

from abacuslite import core
from abacuslite.io.generalio import read_kpt, write_input, write_kpt, write_stru


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_point_kpt_preserves_fractional_coordinates_and_weights(tmp_path):
    path = tmp_path / "KPT"
    path.write_text("K_POINTS\n2\nDirect\n0.25 -0.125 0.5 0.25 Gamma\n"
                    "0.0 5e-1 -0.25 0.75 X # label\n")
    data = read_kpt(path)
    np.testing.assert_allclose(data["kpoints"], [[0.25, -0.125, 0.5], [0.0, 0.5, -0.25]])
    assert data["weights"] == [0.25, 0.75]


@pytest.mark.parametrize("order", [("legacy", "latest"), ("latest", "legacy")])
def test_calculator_readers_remain_independent(tmp_path, monkeypatch, order):
    class VersionProfile(core.AbacusProfile):
        def __init__(self, version):
            super().__init__("unused-abacus")
            self._test_version = version

        def version(self):
            return self._test_version

    monkeypatch.setattr(core, "__LEGACYIO__", core.__LEGACYIO__)
    versions = {"legacy": "v3.10.1", "latest": "v3.11.0"}
    energies = {"legacy": -1940.5509086572, "latest": -1940.6311063727}
    calculators = {}
    for name in order:
        directory = tmp_path / name
        calculators[name] = core.Abacus(VersionProfile(versions[name]), directory=directory)
        shutil.copytree(FIXTURES / f"multiframe_md_{name}", directory / "OUT.ABACUS")
        calculators[name].template.suffix = "ABACUS"
        calculators[name].template.calculation = "md"

    # The compatibility default may change; already-created calculators must not.
    for default in ("v3.11.0", "v3.10.1"):
        core.switch_io_backend_version(default)
        for name in reversed(order):
            result = calculators[name].template.read_results(tmp_path / name)
            assert result["energy"] == pytest.approx(energies[name])


def test_bare_39_version_resets_compatibility_switch(monkeypatch):
    monkeypatch.setattr(core, "__LEGACYIO__", core.__LEGACYIO__)
    core.switch_io_backend_version("v3.11.0")
    assert core.switch_io_backend_version("v3.9.0") is True


def test_fixed_density_uses_upstream_output_directory_default(monkeypatch, tmp_path):
    """Base fixed-density calculations retain upstream OUT.ABACUS discovery."""
    from abacuslite import Abacus

    calculator = object.__new__(Abacus)
    calculator.profile = object()
    calculator.directory = tmp_path
    captured = {}

    def fake_restart(cls, **kwargs):
        captured.update(kwargs)
        return kwargs

    monkeypatch.setattr(Abacus, "restart", classmethod(fake_restart))
    calculator.fixed_density({"mode": "gamma", "nk": 1})

    assert captured["inp"]["read_file_dir"] == "OUT.ABACUS"


def test_fixed_density_uses_source_suffix_and_keeps_explicit_charge_directory(monkeypatch, tmp_path):
    calculator = object.__new__(core.Abacus)
    calculator.profile = object()
    calculator.directory = tmp_path
    calculator.parameters = {"suffix": "CUSTOM"}
    captured = []

    def fake_restart(cls, **kwargs):
        captured.append(kwargs)
        return kwargs

    monkeypatch.setattr(core.Abacus, "restart", classmethod(fake_restart))
    calculator.fixed_density({"mode": "gamma", "nk": 1}, inp={"suffix": "NSCF"})
    calculator.fixed_density({"mode": "gamma", "nk": 1},
                             inp={"suffix": "NSCF", "read_file_dir": "CHARGE_ARCHIVE"})

    assert captured[0]["inp"]["read_file_dir"] == "OUT.CUSTOM"
    assert captured[1]["inp"]["read_file_dir"] == "CHARGE_ARCHIVE"


def test_restart_reads_input_selected_stru_and_kpt(monkeypatch, tmp_path):
    write_input({"stru_file": "CURRENT.STRU", "kpoint_file": "CURRENT.KPT"},
                tmp_path / "INPUT")
    write_stru(Atoms('H', positions=[[0, 0, 0]], cell=[8, 8, 8]),
               tmp_path, {'H': 'H.upf'}, fname="CURRENT.STRU")
    write_kpt({"mode": "mp-sampling", "nk": [2, 2, 2], "kshift": [0, 0, 0],
               "gamma-centered": True}, tmp_path / "CURRENT.KPT")
    captured = {}

    def fake_init(self, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(core.Abacus, "__init__", fake_init)
    core.Abacus.restart(profile=object(), directory=tmp_path)
    assert captured["pseudopotentials"] == {"H": "H.upf"}
    assert captured["kpts"]["nk"] == (2, 2, 2)
    assert captured["inp"]["stru_file"] == "CURRENT.STRU"


def test_restart_reads_existing_species_and_kpt_before_filename_overrides(tmp_path):
    class Profile(core.AbacusProfile):
        def version(self):
            return "v3.10.1"

    atoms = Atoms("Fe", cell=[5., 5., 5.])
    old_stru = tmp_path / "OLD.STRU"
    write_stru(atoms, tmp_path, {"Fe": "Fe.upf"}, {"Fe": "Fe.orb"}, fname=old_stru.name)
    old_stru.write_text(old_stru.read_text().rstrip() + " mag 2 angle1 90 sc 1 1 1\n")
    old_kpt = tmp_path / "OLD.KPT"
    old_kpt.write_text("K_POINTS\n1\nDirect\n0 0 0 0.25 Gamma\n")
    write_input({"stru_file": old_stru.name, "kpoint_file": old_kpt.name}, tmp_path / "INPUT")
    originals = old_stru.read_bytes(), old_kpt.read_bytes()

    calc = core.Abacus.restart(profile=Profile("unused-abacus"), directory=tmp_path,
                               inp={"stru_file": "NEXT.STRU", "kpoint_file": "NEXT.KPT"})
    calc.write_input(atoms, properties=["energy"])
    assert "Fe.upf" in (tmp_path / "NEXT.STRU").read_text()
    assert "Fe.orb" in (tmp_path / "NEXT.STRU").read_text()
    assert read_kpt(tmp_path / "NEXT.KPT")["weights"] == [0.25]
    assert (old_stru.read_bytes(), old_kpt.read_bytes()) == originals


@pytest.mark.parametrize("name,invalid_kpts", [
    pytest.param("STRU", None, id="mixed-masses"),
    pytest.param("KPT", {"weights": []}, id="missing-weight"),
    pytest.param("KPT", {"weights": [float("nan")]}, id="nonfinite-weight"),
    pytest.param("KPT", {"kpoints": [(float("inf"), 0, 0)]}, id="nonfinite-coordinate"),
    pytest.param("KPT", {"coordinate": "Line"}, id="invalid-coordinate-system"),
    pytest.param("KPT", {"nk": 0, "kpoints": [], "weights": []}, id="empty-points"),
    pytest.param("KPT", {"nk": 2}, id="mismatched-point-count"),
])
def test_invalid_input_does_not_replace_its_existing_file(tmp_path, name, invalid_kpts):
    class Profile(core.AbacusProfile):
        def version(self):
            return "v3.10.1"

    atoms = Atoms("Si2", positions=[[0, 0, 0], [1, 1, 1]], cell=[5., 5., 5.])
    kpts = {"mode": "point", "nk": 1, "coordinate": "Direct",
            "kpoints": [(0.0, 0.0, 0.0)], "weights": [1.0]}
    calc = core.Abacus(profile=Profile("unused-abacus"), directory=tmp_path,
                       pseudopotentials={"Si": "Si.upf"}, kpts=kpts)
    calc.write_input(atoms, properties=["energy"])
    active = tmp_path / name
    before = active.read_bytes()
    previous_backup = tmp_path / f"{name}.bak.0"
    previous_backup.write_bytes(b"previous backup\n")
    if name == "STRU":
        atoms.set_masses([28., 29.])
    else:
        calc.parameters["kpts"] = {**kpts, **invalid_kpts}
    with pytest.raises(ValueError):
        calc.write_input(atoms, properties=["energy"])
    assert active.read_bytes() == before
    assert list(tmp_path.glob(f"{name}.bak.*")) == [previous_backup]
    assert previous_backup.read_bytes() == b"previous backup\n"


def test_restart_with_explicit_kpts_does_not_require_kpt_file(monkeypatch, tmp_path):
    write_input({}, tmp_path / "INPUT")
    write_stru(Atoms('H', positions=[[0, 0, 0]], cell=[8, 8, 8]),
               tmp_path, {'H': 'H.upf'})
    captured = {}

    def fake_init(self, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(core.Abacus, "__init__", fake_init)
    explicit = {"mode": "point", "nk": 1, "coordinate": "Direct",
                "kpoints": [(0.0, 0.0, 0.0)]}
    core.Abacus.restart(profile=object(), directory=tmp_path, kpts=explicit)
    assert captured["kpts"] is explicit


@pytest.mark.parametrize("input_sampling,override", [
    ({"gamma_only": True}, {}),
    ({"kspacing": 0.2}, {}),
    ({}, {"kspacing": "0.2 0.2 0.2"}),
    ({}, {"kspacing": [0.2, 0.2, 0.2]}),
    ({}, {"kspacing": (0.2, 0.2, 0.2)}),
])
def test_restart_without_kpt_keeps_implicit_sampling(monkeypatch, tmp_path,
                                                      input_sampling, override):
    write_input(input_sampling, tmp_path / "INPUT")
    write_stru(Atoms('H', positions=[[0, 0, 0]], cell=[8, 8, 8]),
               tmp_path, {'H': 'H.upf'})
    captured = {}

    def fake_init(self, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(core.Abacus, "__init__", fake_init)
    core.Abacus.restart(profile=object(), directory=tmp_path, inp=override)
    assert "kpts" not in captured
    assert all(captured["inp"][key] == str(value)
               for key, value in input_sampling.items())
    assert all(captured["inp"][key] == value for key, value in override.items())


def test_restart_without_kpt_fails_for_explicit_sampling(tmp_path):
    write_input({"gamma_only": False, "kspacing": 0}, tmp_path / "INPUT")
    write_stru(Atoms('H', positions=[[0, 0, 0]], cell=[8, 8, 8]),
               tmp_path, {'H': 'H.upf'})
    with pytest.raises(FileNotFoundError, match='KPT'):
        core.Abacus.restart(profile=object(), directory=tmp_path)


def test_abacusprofile_version_keeps_native_probe(monkeypatch):
    """The base abacuslite profile should not contain ATST's fallback policy."""
    from abacuslite import AbacusProfile

    calls = []

    def fake_read_stdout(command):
        calls.append(command)
        return "ABACUS version v3.9.0.17\n"

    from abacuslite import core

    monkeypatch.setattr(core, "read_stdout", fake_read_stdout)

    profile = AbacusProfile("mpirun -np 4 abacus")

    assert profile.version() == "v3.9.0.17"
    assert calls == [["mpirun", "-np", "4", "abacus", "--version"]]


def test_file_safe_backup_preserves_noncanonical_numeric_suffixes(tmp_path):
    """Only canonical non-negative backup indexes should be rotated."""
    from abacuslite.io.generalio import file_safe_backup

    live = tmp_path / "STRU"
    backup0 = tmp_path / "STRU.bak.0"
    leading_zero_backup = tmp_path / "STRU.bak.01"
    signed_positive_backup = tmp_path / "STRU.bak.+1"
    signed_negative_backup = tmp_path / "STRU.bak.-1"

    live.write_text("live\n", encoding="utf-8")
    backup0.write_text("old-zero\n", encoding="utf-8")
    leading_zero_backup.write_text("leading-zero\n", encoding="utf-8")
    signed_positive_backup.write_text("signed-positive\n", encoding="utf-8")
    signed_negative_backup.write_text("signed-negative\n", encoding="utf-8")

    file_safe_backup(live)

    assert not live.exists()
    assert backup0.read_text(encoding="utf-8") == "live\n"
    assert (tmp_path / "STRU.bak.1").read_text(encoding="utf-8") == "old-zero\n"
    assert leading_zero_backup.read_text(encoding="utf-8") == "leading-zero\n"
    assert signed_positive_backup.read_text(encoding="utf-8") == "signed-positive\n"
    assert signed_negative_backup.read_text(encoding="utf-8") == "signed-negative\n"
