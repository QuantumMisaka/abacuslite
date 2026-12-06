# Changelog

## Unreleased

- Normalize running-log geometry to Cartesian Angstrom in both public ASE
  readers, including Direct SCF/relax output. Keep raw trajectory dictionaries
  file-native.
  Callers that manually rescaled returned `Atoms.positions` must stop doing so.
- Clarify that output `pbc=True` describes the simulation box even for molecules
  in vacuum; nonperiodic analysis requires an explicit caller-selected copy.
  Named streams are read at their current position without rewinding.

- Read paths and named text streams without closing caller-owned streams;
  report periodic boundary conditions for both SCF and MD output. Parse STRU
  options by keyword while preserving valid bare mobility triplets.

- Keep tests, recorded output, examples, development scripts and historical
  documents out of published distributions. Test both the installed wheel and
  a wheel rebuilt from the sdist with assets from the same source revision.

- Preserve the STRU-matched result for file-backed SCF calculations and the
  final parsed result for native relaxation and MD. Restore the caller's atom
  order in both paths.
- Support develop's fixed-name and per-step eigenvalue files. Match spectra
  by ionic step and preserve energies and forces when a spectrum is absent.
  Discover spectra only from files with supported output names.
- Read the original STRU species and KPT for `restart()` before applying
  output filename overrides. Omitted spin angles default to zero, and a
  missing per-atom magnitude uses the species initial moment.
- Preserve fractional weights on explicit KPT read/write round trips. Accept
  optional trailing KPT labels and signed integers in explicit STRU mobility
  flags. Validate STRU data before writing. Apply explicit KPT read validation
  before replacing the file.
- Writing new input leaves existing `abacus.json` files available for
  downstream workflows that use them as completion markers.
- Accept signed Cartesian noncollinear moments in STRU input and keep vector
  moments in `calc.results` without mutating ASE's global property registry.
- Export only values accepted by ASE's `Properties` schema; backend metadata
  such as `efermi` and `energy_without_entropy` remains available in
  `calc.results`. Remove the obsolete global-schema workaround from examples
  and magnetic integration tests.

## 1.2.2

Published on [PyPI](https://pypi.org/project/abacuslite/1.2.2/) on
2026-10-20 (UTC+08:00). Source and release behavior are recorded at
[release commit f8c8b04](https://github.com/QuantumMisaka/abacuslite/tree/f8c8b045fa3a76ad4c2fdd92c828fda5155f6f34).

- Define the public calculator/I/O contract and the retained compatibility
  surface; add installed-package behavior checks using real output fixtures.
- Preserve noncollinear vector moments in file-backed calculator results
  without requiring callers to modify ASE's global property registry. Ordinary
  energies, bands and collinear results retain their existing semantics.
- Run the engine compatibility matrix through public APIs without inspecting
  private reader state or patching ASE's magnetic-property definitions.

## 1.2.1

Published on [PyPI](https://pypi.org/project/abacuslite/1.2.1/) on
2026-10-20 (UTC+08:00).

### Fixed

- Preserve `energy = free_energy = E_KohnSham`, the force-consistent ABACUS
  functional, and expose `energy_without_entropy = E_KohnSham - E_entropy(-TS)`
  separately when the entropy term is present. This repairs the missing
  no-entropy handoff needed by ATST's reference-only FCP v2 comparison without
  changing ASE optimizer energies. Both legacy and latest readers retain
  frame-local metadata through the file-backed calculator.

## 1.2.0

Published on [PyPI](https://pypi.org/project/abacuslite/1.2.0/) on
2026-10-19 (UTC+08:00).

### Added

- Default `pseudo_dir` and `orbital_dir` to `ABACUS_PP_PATH` and
  `ABACUS_ORB_PATH` when the profile arguments are omitted (`None`); explicit
  values, including an empty string, are preserved. These are the package's
  only asset-directory environment defaults.

### Fixed

- Write ASE atom masses to STRU for each chemical species, including isotope
  masses; reject different masses within one species before creating the file.
- Resolve fixed-density charge input from the source calculation's output
  suffix, while retaining an explicitly supplied `read_file_dir`.
- Restart from the STRU filename selected by INPUT and read KPT only when
  needed. Explicit k-points and implicit gamma/kspacing sampling no longer
  require a KPT file; other missing KPT files still fail.

## 1.1.0

Published on [PyPI](https://pypi.org/project/abacuslite/1.1.0/) on
2026-10-18 (UTC+08:00).

- Provide the independent ASE plugin as a wheel and source distribution with
  unchanged public imports. Preserve the validated runtime from the final
  candidate; the stable release adds packaging, documentation and release gates.

- Honor explicit engine/consumer pytest markers and reject unknown markers or
  configuration keys; offline tests no longer depend on checkout directory or
  function names. Validate wheel and sdist tests outside the checkout, and
  include the source-only test launchers in the sdist.
- Restore the skipped pseudopotential/orbital filename-selection tests with
  self-contained temporary assets, without requiring an ABACUS installation.
- Give cell relaxation, DOS and metadynamics examples separate calculation
  directories, and use the standard `abacus` command in the NEB default launcher.
  Check default and overridden example settings before engine execution.
- Preserve explicit ASE atomic velocities in STRU, converting from Angstrom
  per ASE time unit to Bohr per atomic time unit and maintaining species order;
  atoms without velocities retain the existing zero initialization.
- Prefer `MD_dump` for LTS native MD geometry; retain complete single-file
  `running_md.log` trajectories when no dump exists. Assemble physical
  Angstrom coordinates/cells and periodic ASE frames, recognize unpadded LTS
  ionic-step headers, and reject incomplete geometry or malformed dumps
  without changing SCF/relax output semantics.
- Align the default SCF structure-identity tolerance with ATST 2.2.9:
  `1e-5` Angstrom for cell components and periodic Cartesian residuals,
  with `rtol=0`. Explicit `atol` overrides remain supported. The former
  `1e-5` to `1e-4` interval is now rejected rather than silently selecting
  a mismatching SCF frame; native relax/MD last-frame selection is unchanged.
- Establish an independent source package from ABACUS develop `4b92455ca`,
  retaining original attribution, module paths and socket support.
- Integrate ATST SCF structure-frame matching, periodic equivalence and atom
  mapping validation, actual STRU filename handling, and Fermi-level retention.
- Correct decimal point-KPT parsing and tolerate absent Fermi levels.
- Normalize Cartesian log coordinates by the lattice constant when matching
  SCF frames to STRU, for both output readers.
- Convert latest-format native MD `MD_dump` lattice vectors from alat units to
  Angstrom and mark those ASE frames periodic; dump-reader dictionaries and
  their already-Angstrom Cartesian positions retain their existing units.
- Keep the upstream read-only `eig_occ.txt` behavior: repeated collection no
  longer consumes the input file. This intentionally differs from old ATST.
- Isolate each calculator's output-format selection; compatibility switch
  calls affect new bare templates only, not existing calculator instances.
- Add persistent installed ATST/Forge consumer CI, bidirectional reader
  isolation regressions and a cross-repository compatibility guide.
- Make all examples accept explicit engine/asset environment settings and
  document source layout, installation and consumer migration.
- Separate offline tests from opt-in engine tests and package source fixtures.
- Raise the ASE dependency floor to 3.28 for the supported candidate matrix;
  this release does not claim the old unverified `ase>=3.22` range.

Source and release behavior are recorded at
[release commit 94a26e4](https://github.com/QuantumMisaka/abacuslite/tree/94a26e4c7f31ed817eac36c871ff74a7b7abe418).
Existing consumers must validate their installed integration
before removing vendored implementations or changing production dependencies.
