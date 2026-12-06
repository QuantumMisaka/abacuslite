'''implements the parser for the latest version of ABACUS'''
import re
import shutil
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from ase.atoms import Atoms
from ase.calculators.singlepoint import (
    SinglePointKPoint,
    SinglePointDFTCalculator
)
from ase.units import GPa
from ase.stress import full_3x3_to_voigt_6_stress

# some output formats are not updated,
# for these cases, we import from the legacyio module
from abacuslite.io.legacyio import (
    _read_log_source,
    read_kpoints_from_running_log,
    read_energies_from_running_log,
    read_traj_from_md_dump,
    read_magmom_from_running_log,
    is_invalid_arr,
    find_final_info_with_iter_header
)
from abacuslite.io.generalio import _running_log_geometry, energy_components


def find_eig_occ_files(directory: Path,
                       running_log_lines: Optional[List[str]] = None) -> List[Path]:
    '''Discover eigenvalue/occupation files in the output directory.

    ABACUS writes eigenvalue data in three layouts depending on
    ``out_app_flag``:

    - mode 0: one fixed ``eig_occ.txt`` holding only the latest written frame;
    - mode 1: one fixed ``eig_occ.txt`` holding every written frame;
    - mode 2: one ``eig_occg{N}.txt`` per written ionic step.

    Recognized announcements in ``running_log_lines`` restrict discovery to
    the files named by the current run, so stale files left in a reused output
    directory by an earlier run are ignored.  An announced file that is
    missing is dropped instead of falling back to an unannounced file: the
    log is authoritative for the layout of the current run, and an old
    ``eig_occ.txt`` must not be reported as the current results.  If the log
    carries no such announcement (older builds or hand-written fixtures),
    the filename based discovery below is used instead.

    Parameters
    ----------
    directory : Path
        The ``OUT.${suffix}`` directory to search.
    running_log_lines : list of str, optional
        Lines of the running log of the current run.

    Returns
    -------
    list of Path
        Sorted list of eigenvalue files.  Empty when none are found.
    '''
    def identify_step(path: Path) -> Optional[int]:
        if path.name == 'eig_occ.txt':
            return 0
        match = re.fullmatch(r'eig_occg(\d+)\.txt', path.name)
        return int(match[1]) if match else None

    if running_log_lines is not None:
        announced: Dict[Path, int] = {}
        for line in running_log_lines:
            match = re.search(r'Write\s+Eigenvalues and occupations to file:\s*(\S+)',
                              line, re.IGNORECASE)
            if match is None:
                continue
            candidate = directory / Path(match.group(1)).name
            step = identify_step(candidate)
            if step is not None:
                announced[candidate] = step
        if announced:
            # Keep the layout announced by this run, even if its files are gone.
            existing = (path for path in announced if path.is_file())
            return sorted(existing, key=announced.__getitem__)

    single = directory / 'eig_occ.txt'
    if single.is_file():
        return [single]
    numbered: Dict[Path, int] = {}
    for candidate in directory.glob('eig_occg*.txt'):
        step = identify_step(candidate)
        if step is not None and candidate.is_file():
            numbered[candidate] = step
    return sorted(numbered, key=numbered.__getitem__)


def read_band_from_eig_occ_files(files: List[Path]) -> List[Dict[str, np.ndarray]]:
    '''Read eigenvalue/occupation data from one or more eig_occ files.

    When multiple numbered files are given (mode 2), each file contributes
    one frame.  When a single file is given (mode 0/1), the frames are
    parsed from its internal ``# Ionic_Step`` markers.

    Parameters
    ----------
    files : list of Path
        Files returned by :func:`find_eig_occ_files`.

    Returns
    -------
    list of dict
        A list of dictionaries containing the k-points and band energies.
        Each dictionary has keys 'k', 'e', and 'occ'.
    '''
    if not files:
        return []
    if len(files) == 1:
        return read_band_from_eig_occ(files[0])

    # Mode 2: concatenate the per-step files and parse them together.
    raw: List[str] = []
    for fn in files:
        with open(fn) as f:
            raw.extend(f.readlines())
    return read_band_from_eig_occ(raw)

def read_esolver_type_from_running_log(src: str | Path | List[str]) \
    -> str:
    '''
    read the esolver type from the ABACUS running log file.

    Parameters
    ----------
    fn : str
        The path to the ABACUS running log file.
    
    Returns
    -------
    str
        The esolver type used in the ABACUS calculation.
    '''
    if isinstance(src, (str, Path)):
        with open(src) as f:
            raw = f.readlines()
    else: # assume the src is the return of the readlines()
        raw = src
    # with open(fn) as f:
    #     raw = f.readlines()
    raw = [l.strip() for l in raw]
    raw = [l for l in raw if l] # remove empty lines

    # search for the line with information like:
    # "#ENERGY SOLVER# ksdft_lcao"
    lines = [
        re.match(r'#ENERGY SOLVER#\s+(\S+)', l)
        for l in raw
    ]
    eslvtyp = [m.group(1) for m in lines if m is not None]
    assert len(set(eslvtyp)) == 1, \
           f'Inconsistent esolver type: {set(eslvtyp)}'
    return eslvtyp[0]

def read_band_from_running_log(src: str | Path | List[str]):
    '''in the latest branch, the band information is removed from running log.
    This function is only for backward compatibility. To get the band information,
    please call the "read_band_from_eig_occ" function.'''
    return None

def read_band_from_eig_occ(src: str | Path | List[str]) \
    -> List[Dict[str, np.ndarray]]:
    '''read the OUT.${suffix}/eig_occ.txt
    
    Parameters
    ----------
    src : str or Path or list of str
        The path to the ABACUS running log file or the return of the readlines() method.
    
    Returns
    -------
    list of dict
        A list of dictionaries containing the k-points and band energies.
        Each dictionary has keys 'k' and 'e', where 'k' is a list of k-point
        coordinates and 'e' is a numpy array of band energies.
    '''
    if isinstance(src, (str, Path)):
        with open(src) as f:
            raw = f.readlines()
    else: # assume the src is the return of the readlines()
        raw = src
    # with open(fn) as f:
    #     raw = f.readlines()
    raw = [l.strip() for l in raw]
    raw = [l for l in raw if l] # remove empty lines

    # The current writer emits the one-based step after the marker
    # ("# Ionic_Step N"), while older outputs wrote it before
    # ("N     # Ionic_Step", and "N     # ionic step" before the keyword was
    # unified).  All three spellings are accepted case-insensitively.
    step_header_pat = r'^(?:\s*#\s*Ionic[ _]Step\s+(\d+)\s*' \
                    + r'|\s*(\d+)\s*#\s*Ionic[ _]Step\s*)$'
    step_matches = [re.match(step_header_pat, l, re.IGNORECASE) for l in raw]
    steps = [int(m.group(1) or m.group(2)) for m in step_matches if m]
    nframe = len(steps)
    ekb_leading_pat = r'spin=(\d)\s+k-point=(\d+)/(\d+)\s+Cartesian=\s*' \
                    + r'(-?\d(\.\d+)?(e-\d+)?)\s+' \
                    + r'(-?\d(\.\d+)?(e-\d+)?)\s+' \
                    + r'(-?\d(\.\d+)?(e-\d+)?)\s+' \
                    + r'\(\d+\s+plane wave\)'
    # from the ekb leading line, there are nspin, nk information, also the 
    # coordinate of kpoints
    iekb = [i for i, l in enumerate(raw) if re.match(ekb_leading_pat, l)]
    assert len(iekb) > 0, f'No k-point found'
    
    k_raw = [re.match(ekb_leading_pat, raw[i]).groups() for i in iekb]
    
    # spin
    ispin = [int(g[0]) for g in k_raw]
    assert all(i in [1, 2] for i in ispin) # what about nspin 4?
    nspin = len(set(ispin))
    assert nspin in [1, 2]
    
    # k-points
    nk = [int(g[2]) for g in k_raw]
    nk = set(nk)
    assert len(nk) == 1, f'Sampling on k-points changed during the calculation: {nk}'
    nk = nk.pop()
    ik = [int(g[1]) for g in k_raw]
    assert all(i-1 in range(nk) for i in ik), f'k-point index out of range: {ik}'
    assert len(ik) == nframe * nspin * nk
    k  = np.array([[float(g[i]) for i in [3, 6, 9]] for g in k_raw])
    assert k.shape == (nframe * nspin * nk, 3)
    k = k.reshape((nframe, nspin, nk, 3))

    ekbpat  = r'\d+\s+'
    ekbpat += r'(-?\d+(\.\d+)?([eE][+-]?\d+)?)\s+'
    ekbpat += r'(-?\d+(\.\d+)?([eE][+-]?\d+)?)'
    iekb = [i for i, l in enumerate(raw) if re.match(ekbpat, l)]
    assert len(iekb) > 0, f'No band energy found'
    assert len(iekb) % (nspin*nk) == 0
    nb = len(iekb) // (nframe * nspin * nk)
    ekb_raw = np.array([list(map(float, raw[i].split()[1:])) for i in iekb])
    assert ekb_raw.shape == (nframe * nspin * nk * nb, 2)
    ekb_raw = ekb_raw.reshape(nframe, nspin, nk, nb, 2)
    ekb, occ = ekb_raw[:, :, :, :, 0], ekb_raw[:, :, :, :, 1]

    return [{'step': si, 'k': ki, 'e': eki, 'occ': occi}
            for si, ki, eki, occi in zip(steps, k, ekb, occ)]


def align_eig_frames(elecstate: List[Dict[str, np.ndarray]],
                     step_ids: List[int]) \
        -> List[Optional[Dict[str, np.ndarray]]]:
    '''Align written eigenvalue frames with the ionic steps of a trajectory.

    ABACUS may write fewer eigenvalue frames than there are ionic steps, for
    example when ``out_freq_ion > 1`` skips steps or when ``out_app_flag=0``
    keeps only the final snapshot.  Frames are matched by their recorded
    ``Ionic_Step`` ID; a step without a written frame yields ``None`` instead
    of borrowing the spectrum of another step.

    Parameters
    ----------
    elecstate : list of dict
        Frames returned by :func:`read_band_from_eig_occ_files`.
    step_ids : list of int
        One-based ionic step of every trajectory frame, in order.

    Returns
    -------
    list of dict or None
        One entry per element of ``step_ids``; ``None`` where no eigenvalue
        frame was written.
    '''
    by_step = {frame['step']: frame for frame in elecstate if 'step' in frame}
    return [by_step.get(step) for step in step_ids]

def read_traj_from_running_log(src: str | Path | List[str]) \
    -> List[Dict[str, np.ndarray|str]]:
    '''
    read the trajectory from the ABACUS running log file. 
    NOTE: in MD runs, the trajectory is not recorded in the running log file.

    Parameters
    ----------
    fn : str
        The path to the ABACUS running log file.
    
    Returns
    -------
    list of dict
        A list of dictionaries containing the coordinate system, cell, elements
        and the coordinates of the atoms. Each dictionary has keys 'coordinate',
        'cell', 'cell_unit', 'alat_in_angstrom', 'elem', and 'coords'. 
        The values are numpy arrays or strings.
        - 'coordinate': string, the coordinate system, e.g., 'Cartesian' or 'Direct'
        - 'cell': numpy array of shape (3, 3)
        - 'cell_unit': string, the unit of the cell, e.g., 'Angstrom'
        - 'alat_in_angstrom': float, the lattice constant in Angstrom
        - 'elem': list of strings, the chemical symbols of the elements
        - 'coords': numpy array of shape (natoms, 3), the coordinates of the atoms
    '''
    if isinstance(src, (str, Path)):
        with open(src) as f:
            raw = f.readlines()
    else: # assume the src is the return of the readlines()
        raw = src
    # with open(fn) as f:
    #     raw = f.readlines()
    raw = [l.strip() for l in raw]
    raw = [l for l in raw if l] # remove empty lines

    # search for the total number of atoms
    # r'TOTAL ATOM NUMBER = (\d+)'
    natoms = [re.search(r'TOTAL ATOM NUMBER\s*=\s*(\d+)', l) for l in raw]
    natoms = [int(n.group(1)) for n in natoms if n]
    assert len(set(natoms)) == 1, \
           f'Inconsistent number of atoms: {set(natoms)}'
    natoms = natoms[0]

    # search for the coordinate system
    # r'^([DIRECT|CARTESIAN]) COORDINATES$'
    coordinate = [re.match(r'^(DIRECT|CARTESIAN) COORDINATES', l) for l in raw]
    coordinate = [l.group(1).lower().capitalize() for l in coordinate if l]
    assert len(set(coordinate)) == 1, \
           f'Inconsistent coordinate system: {set(coordinate)}'
    coordinate = coordinate[0]

    # search for the cell, but first get the "a0": lattice constant
    # r'lattice constant (Angstrom) = (-?\d+(\.\d+)?)'
    a0 = [re.search(r'lattice constant \(Angstrom\)\s*=\s*(-?\d+(\.\d+)?)', l,
                    re.IGNORECASE) for l in raw]
    a0 = [float(n.group(1)) for n in a0 if n]
    assert len(set(a0)) == 1, f'Inconsistent lattice constant: {set(a0)}'
    a0 = a0[0]
    # then the cell
    # r'^Lattice vectors: \(Cartesian coordinate: in unit of a\_0\)$'
    icell = [i for i, l in enumerate(raw)
                if re.match(r'^Lattice vectors: \(Cartesian coordinate: in unit of a_0\)$', l)]
    assert len(icell) > 0, f'No cell found'
    # nframe = len(icell) # will be 1 for cell-invariant MD
    # assert nframe > 0, f'Invalid trajectory with length {nframe}')
    cell_raw = [raw[i+1:i+1+3] for i in icell]
    cell = [np.array([list(map(float, l.split())) for l in c]) * a0
            for c in cell_raw] # convert to Angstrom
    assert all(c.shape == (3, 3) for c in cell), \
           f'Unexpected shape of cell: {[c.shape for c in cell]}'

    # search for the elements and coordinates
    coord_leading_pat = r'atom\s+x\s+y\s+z\s+mag' # what about nspin 4?
    icoord = [i for i, l in enumerate(raw) if re.match(coord_leading_pat, l)]
    nframe = len(icoord)
    coord_raw = np.array([l.split() for i in icoord for l in raw[i+1:i+1+natoms]])
    elem = coord_raw[:, 0].astype(str).reshape((nframe, natoms))
    coords = coord_raw[:, 1:4].astype(float).reshape((nframe, natoms, 3))
    mag = coord_raw[:, 4].astype(float).reshape((nframe, natoms, ))

    cell = np.array(cell).reshape(-1, 3, 3)
    if cell.shape[0] == 1:
        cell = [cell[0] for _ in range(nframe)]
    assert len(cell) == nframe, \
           f'Unexpected number of cells: {len(cell)}, ' \
           f'expected {nframe}'
    return [{
        'coordinate': coordinate,
        'cell': c,
        'cell_unit': 'Angstrom',
        'alat_in_angstrom': a0,
        'elem': e,
        'coords': co
    } for c, e, co in zip(cell, elem, coords)]

def read_forces_from_running_log(src: str | Path | List[str]) \
    -> List[np.ndarray]:
    '''
    read the forces from the ABACUS running log file.

    Parameters
    ----------
    src : str or Path or list of str
        The path to the ABACUS running log file or the return of the readlines() method.
    
    Returns
    -------
    list of numpy array
        A list of numpy arrays containing the forces on each atom.
        Each array has shape (natoms, 3).
    '''
    if isinstance(src, (str, Path)):
        with open(src) as f:
            raw = f.readlines()
    else: # assume the src is the return of the readlines()
        raw = src
    # with open(fn) as f:
    #     raw = f.readlines()
    raw = [l.strip() for l in raw]
    raw = [l for l in raw if l] # remove empty lines

    # iteratively search for the forces, which led by the title `#TOTAL-FORCE (eV/Angstrom)#`
    forces, istart = [], 0
    while istart < len(raw):
        ith = None # index of the table header
        for i, l in enumerate(raw[istart:]):
            if re.match(r'#\s*TOTAL\-FORCE\s*\(eV\s*/Angstrom\)\s*#', l, re.IGNORECASE):
                ith = i
                break
        if ith is None: # no forces found
            break
        # otherwise
        # search for the first line that matches the pattern
        FORCEPAT_ = r'\s*([A-Z][a-z]?\d+)\s+(-?\d+(\.\d+)?)\s+(-?\d+(\.\d+)?)\s+(-?\d+(\.\d+)?)'
        itb = None # index of the first line of the table body
        for i, l in enumerate(raw[istart+ith+1:]):
            if re.match(FORCEPAT_, l):
                itb = i
                break
        if itb is None: # no content found
            break
        # otherwise
        jtb = None # index of the last line of the table body
        for j, l in enumerate(raw[istart+ith+1+itb:]):
            if not re.match(FORCEPAT_, l):
                jtb = j
                break
        if jtb is None: # no content found
            break
        
        # truncate the force table and append
        force_raw = raw[istart+ith+1+itb:istart+ith+1+itb+jtb]
        force = np.array([list(map(float, l.split()[1:])) for l in force_raw])
        forces.append(force)

        # update the istart
        istart += ith + itb + jtb + 1

    return forces

def read_stress_from_running_log(src: str | Path | List[str]) \
    -> List[np.ndarray]:
    '''
    read the stress from the ABACUS running log file.

    Parameters
    ----------
    src : str or Path or list of str
        The path to the ABACUS running log file or the return of the readlines() method.
    
    Returns
    -------
    list of numpy array
        A list of numpy arrays containing the stress on each atom.
        Each array has shape (3, 3).
    '''
    if isinstance(src, (str, Path)):
        with open(src) as f:
            raw = f.readlines()
    else: # assume the src is the return of the readlines()
        raw = src
    # with open(fn) as f:
    #     raw = f.readlines()
    raw = [l.strip() for l in raw]
    raw = [l for l in raw if l] # remove empty lines

    # iteratively search for the stress, which led by the title `#TOTAL-STRESS (kbar)#`
    stresses, istart = [], 0
    
    while istart < len(raw):
        ith = None # index of the table header
        for i, l in enumerate(raw[istart:]):
            if re.match(r'#\s*TOTAL\-STRESS\s*\(kbar\)\s*#', l, re.IGNORECASE):
                ith = i
                break
        if ith is None: # no stress found
            break
        # otherwise
        # search for the first line that matches the pattern
        STRESSPAT_ = r'\s*(-?\d+(\.\d+)?)\s+(-?\d+(\.\d+)?)\s+(-?\d+(\.\d+)?)'
        itb = None # index of the first line of the table body
        for i, l in enumerate(raw[istart+ith+1:]):
            if re.match(STRESSPAT_, l):
                itb = i
                break
        if itb is None: # no content found
            break
        # otherwise
        jtb = 3 # because the stress tensor would be a (3, 3)-matrix
        
        # truncate the stress table and append
        stress_raw = raw[istart+ith+1+itb:istart+ith+1+itb+jtb]
        stress = np.array([list(map(float, l.split())) for l in stress_raw]).reshape(3, 3)
        # unit: kbar -> GPa
        stresses.append(-0.1 * stress * GPa)

        # update the istart
        istart += ith + itb + jtb + 1

    return stresses

def read_iter_header_from_running_log(src: str | Path | List[str]) \
    -> List[Tuple[int, int]]:
    '''
    read the "iteration header" from the running log, useful for determining
    which is the final iteration. The "iteration header" is defined as:
    ```
    --> #ION MOVE#         1  #ELEC ITER#         3
    ```
    '''
    if isinstance(src, (str, Path)):
        with open(src) as f:
            raw = f.readlines()
    else: # assume the src is the return of the readlines()
        raw = src
    # with open(fn) as f:
    #     raw = f.readlines()
    raw = [l.strip() for l in raw]
    raw = [l for l in raw if l] # remove empty lines

    HEADER_PAT = r'-->\s+#ION MOVE#\s+(\d+)\s+#ELEC ITER#\s+(\d+)'
    res = [re.findall(HEADER_PAT, l) for l in raw]

    return [(int(pack[0][0]), int(pack[0][1])) for pack in res if pack]

def read_abacus_out(fileobj, 
                    index=slice(None), 
                    results_required=True,
                    sort_atoms_with: Optional[List[int]] = None) -> Atoms | List[Atoms]:
    '''Reads the ABACUS output files. This function would be called by
    the AbacusTemplate.read_results() function. The detailed call stack
    is as follows:
       get_potential_energy()
    -> get_property()
    -> calculate()
    -> read_results()
    -> read_abacus_out() *here*

    Supply a path or a named text stream so companion files can be located:
    >>> read_abacus_out(Path("OUT.ABACUS/running_scf.log"), index=-1)

    Parameters
    ----------
    fileobj : str | Path | text stream
        Running-log path or open text stream with a filesystem name.
        Streams remain owned by the caller and are not closed here.
    index : int or slice
        The index of the frames to read.
    results_required : bool
        Retained for compatibility; currently has no effect.
    sort_atoms_with: Optional[List[int]]
        The sort order of the atoms. If not None, the atoms will be sorted
        according to the order in the list.

    Returns
    -------
    atoms : Atoms | List[Atoms]
        Standard ASE geometry: Cartesian positions and cell in Angstrom, with
        the periodic ABACUS simulation box. The attached calculator is a
        `SinglePointDFTCalculator`.
    '''
    log_path, abacus_lines = _read_log_source(fileobj)

    # read the esolver type
    eslvtyp = read_esolver_type_from_running_log(abacus_lines)
    # FIXME: implement read_ksdft_esolver_out instead of read_abacus_out to
    # make flexible esolver support

    # read the structure, with the cell, elem, etc. (nframe)
    # if it is MD run, the trajectories will be in the file MD_dump, instead
    # of the running log
    md_calculation = log_path.name == 'running_md.log'
    trajectory = read_traj_from_md_dump(log_path.parent / 'MD_dump') \
        if md_calculation else read_traj_from_running_log(abacus_lines)

    # read the eigenvalues (nframe, nk, nbnd) written by the current run
    eig_files = find_eig_occ_files(log_path.parent, abacus_lines)
    elecstate = read_band_from_eig_occ_files(eig_files)

    # Associate eigenvalue frames with ionic steps.  The running log carries
    # one "#ION MOVE#" header per ionic step; if it is unavailable or does not
    # match the trajectory, fall back to the one-based step order.  Steps
    # without a written eigenvalue frame stay unavailable instead of reusing
    # another step's spectrum.
    iter_header = read_iter_header_from_running_log(abacus_lines)
    step_ids: List[int] = []
    for ion_move, _ in iter_header:
        if ion_move not in step_ids:
            step_ids.append(ion_move)
    if len(step_ids) != len(trajectory):
        step_ids = list(range(1, len(trajectory) + 1))
    elecstate = align_eig_frames(elecstate, step_ids)

    # read the atomic forces (nframe, nat, 3)
    forces = read_forces_from_running_log(abacus_lines)

    # read the stress (nframe, 3, 3), but may be None
    stress = read_stress_from_running_log(abacus_lines)

    # read all kpoints tables (but only want the first, spinless, with ibz2bz)
    k, _, _, _, _ = read_kpoints_from_running_log(abacus_lines)
    # unpack the kpoints information
    kvecd, wk, _ = k

    # FIXME: in principle, the two spin channels share the same set of
    # the kpoints, so it is not needed to have two sets of kpoints
    # and it is assumed that the sampling of kpoints won't change during
    # the simulation, which is, not exactly to be true for the NPT-MD
    # runs.

    # only keep the energies of the final iteration for each ion step
    energies = find_final_info_with_iter_header(
        read_energies_from_running_log(abacus_lines)[1],
        iter_header
    )
    
    # read the magmom
    magmom = read_magmom_from_running_log(abacus_lines)

    # roughly check the integrity of data from their length consistency
    assert len(trajectory) == len(energies), \
        f'Inconsistent length: {len(trajectory)} != {len(energies)}'
    assert len(trajectory) == len(elecstate), \
        f'Inconsistent length: {len(trajectory)} != {len(elecstate)}'
    if len(forces) == 0:
        forces = [None] * len(trajectory)
    assert len(trajectory) == len(forces), \
        f'Inconsistent length: {len(trajectory)} != {len(forces)}'
    if len(stress) == 0:
        stress = [None] * len(trajectory)
    assert len(trajectory) == len(stress), \
        f'Inconsistent length: {len(trajectory)} != {len(stress)}'
    if len(magmom) == 0:
        magmom = [np.zeros(shape=(len(trajectory[0]['elem'])))] * len(trajectory)

    # loop over the frame...
    images, ind = [], sort_atoms_with
    for frame, estat, mag, frs, strs, ener in zip(
        trajectory, elecstate, magmom, forces, stress, energies):
        # for each frame, a structure can be defined
        ind = ind or list(range(len(frame['elem'])))
        if md_calculation:
            # MD_dump lattice vectors use alat; positions are already Angstrom.
            cell = frame['cell'] * frame['alat_in_angstrom']
            positions = frame['coords']
        else:
            positions, cell = _running_log_geometry(frame)
        atoms = Atoms(symbols=np.array(frame['elem'])[ind].tolist(), 
                      positions=positions[ind],
                      cell=cell,
                      pbc=True,  # ABACUS uses a periodic simulation cell for every run.
                      magmoms=mag[ind])
        # from result, a calculator can be assembled
        # however, sometimes the force and stress is not calculated
        # in this case, we set them to None
        frs  = None if is_invalid_arr(frs)  else frs[ind]
        strs = None if is_invalid_arr(strs) else full_3x3_to_voigt_6_stress(strs)
        atoms.info.update(energy_components(ener))
        calc = SinglePointDFTCalculator(atoms=atoms, energy=ener['E_KohnSham'],
                                        free_energy=ener['E_KohnSham'],
                                        forces=frs, stress=strs,
                                        magmoms=mag[ind], efermi=ener.get('E_Fermi'),
                                        ibzkpts=kvecd, dipole=None)
        # Leave kpts as None when no spectrum was written. ASE interprets
        # an empty list as zero spin channels rather than missing data.
        if estat is not None:
            calc.kpts = []
            for ispn, (ekb, occ) in enumerate(zip(estat['e'], estat['occ'])): # loop over the spin
                calc.kpts += [SinglePointKPoint(weight=wk[ik],
                                                s=ispn,
                                                k=kvecd[ik],
                                                eps_n=ekb[ik,:],
                                                f_n=occ[ik,:])
                              for ik in range(len(kvecd))]
        # attach the calculator to the atoms
        atoms.calc = calc
        images.append(atoms)

    return images[index]
