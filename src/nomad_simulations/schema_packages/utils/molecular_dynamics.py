from __future__ import annotations

from array import array
from collections import namedtuple
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import chain
from typing import TYPE_CHECKING, Any, TypedDict

import ase
import numpy as np
from scipy import sparse
from scipy.stats import linregress

from nomad_simulations.schema_packages.force_field import ParticleParametersContainer

try:
    import MDAnalysis
    import MDAnalysis.analysis.rdf as MDA_RDF
    from MDAnalysis.core._get_readers import get_reader_for
    from MDAnalysis.core.topology import Topology
    from MDAnalysis.core.universe import Universe
    from MDAnalysis.exceptions import NoDataError

    _HAS_MDA = True
except ImportError:
    _HAS_MDA = False
    MDAnalysis = None  # type: ignore

try:
    import networkx

    _HAS_NETWORKX = True
except ImportError:
    _HAS_NETWORKX = False
    networkx = None  # type: ignore

# Import types for type checking only (not at runtime)
if TYPE_CHECKING:
    from MDAnalysis import Universe as MDAUniverse
    from structlog.stdlib import BoundLogger

from nomad import atomutils
from nomad.metainfo import MetainfoReferenceError, MSection
from nomad.units import ureg
from nomad.utils import get_logger

from nomad_simulations.schema_packages.model_system import (
    Configuration,
    ModelSystem,
    SystemDefinition,
)
from nomad_simulations.schema_packages.outputs import TrajectoryOutputs
from nomad_simulations.schema_packages.particle_state import CGBeadState

LOGGER = get_logger(__name__)


class MolecularRDFResults(TypedDict):
    """Type definition for molecular radial distribution function results."""

    n_smooth: int
    n_prune: int
    type: str
    types: list[str]
    variables_name: list[list[str]]
    bins: list[Any]  # list of pint Quantity arrays
    value: list[np.ndarray]
    frame_start: list[int]
    frame_end: list[int]


class MolecularMSDResults(TypedDict):
    """Type definition for molecular mean squared displacement results."""

    type: str
    direction: str
    types: list[str]
    times: np.ndarray  # pint Quantity array
    value: np.ndarray  # pint Quantity array
    diffusion_constant: np.ndarray  # pint Quantity array
    error_diffusion_constant: np.ndarray


class RadiusOfGyrationResults(TypedDict):
    """Type definition for radius of gyration calculation results."""

    times: np.ndarray  # pint Quantity array (or plain array if no time units)
    value: np.ndarray  # pint Quantity array in angstrom
    n_frames: int


class MolecularRadiusOfGyrationResults(TypedDict):
    """Type definition for molecular radius of gyration results with metadata."""

    times: np.ndarray  # pint Quantity array (or plain array if no time units)
    value: np.ndarray  # pint Quantity array in angstrom
    n_frames: int
    label: str  # molecule label with index
    system_ref: Any  # reference to the molecule section


# Module-level constants for molecular dynamics calculations
MAX_MOLECULES_PERFORMANCE_WARNING = (
    50000  # Threshold for performance warning in MSD calculations
)


def _log_missing_dependency(dependency: str, calculation: str) -> str:
    """
    Generates a standardized warning message for missing dependencies.

    Args:
        dependency: The required dependency (e.g., 'universe', 'bead_groups')
        calculation: The calculation being attempted (e.g., 'RDF', 'MSD', 'radius of gyration')

    Returns:
        A formatted warning message string
    """
    return f'{dependency} required to calculate {calculation}.'


def _check_package_dependency(
    package_name: str, function_name: str, extras_name: str = 'md'
) -> bool:
    """
    Checks if a required package is available and logs an error if not.

    Args:
        package_name: The name of the package (e.g., 'MDAnalysis', 'networkx')
        function_name: The name of the function requiring the package
        extras_name: The extras group to install (default: 'md')

    Returns:
        True if the package is available, False otherwise
    """
    is_available = False
    if package_name.lower() == 'mdanalysis':
        is_available = _HAS_MDA
    elif package_name.lower() == 'networkx':
        is_available = _HAS_NETWORKX

    if not is_available:
        LOGGER.error(
            f'{function_name} requires {package_name}. '
            f'Please install with `pip install nomad-simulations[{extras_name}]`.'
        )
        return False
    return True


class BeadGroup:
    """Expose compound centers as bead positions for MDAnalysis RDF and MSD analyses.

    Wrap an AtomGroup with ``positions``, ``universe``, and a bead count so that
    analyses can operate on compound centers instead of individual atoms.

    Args:
        atoms (MDAnalysis.core.groups.AtomGroup): Selected atoms containing the
            complete compounds to be analyzed.
        compound (str): Grouping used to calculate centers of mass. Accepts
            'molecules', 'residues', 'segments', or 'fragments'; defaults to
            'molecules'. Molecules are identified by their ``molnums``, not by
            bond-connected fragments.

    Note:
        Positions are cached for the current trajectory frame and recalculated
        when the frame changes. Multi-site centers use MDAnalysis center-of-mass
        calculations with unwrapping, requiring masses and suitable bond topology.
        When every selected molecule has a single site, its position is used
        directly in molecule-ID order without requiring masses or bonds.

    Adapted from Richard Gowers's original ``BeadGroup`` example, with performance
    improvements and molecule-ID grouping:
    https://github.com/MDAnalysis/mdanalysis/issues/1891#issuecomment-387138110
    """

    def __init__(self, atoms, compound='molecules'):
        """Group atoms by the requested compound and cache centers per frame."""
        self._atoms = atoms
        self.compound = compound
        if compound == 'molecules':
            molnums, counts = np.unique(self._atoms.molnums, return_counts=True)
            self._nbeads = len(molnums)
            self._single_site = np.all(counts == 1)
            self._single_site_order = np.argsort(self._atoms.molnums, kind='stable')
        else:
            self._nbeads = len(getattr(self._atoms, self.compound))
            self._single_site = False
        # for caching
        self._cache = {}
        self._cache['positions'] = None
        self.__last_frame = None

    def __len__(self):
        return self._nbeads

    @property
    def positions(self):
        # cache positions for current frame
        if self.universe.trajectory.frame != self.__last_frame:
            if self._nbeads == 0:
                self._cache['positions'] = np.empty((0, 3))
            elif self.compound == 'molecules' and self._single_site:
                # A one-particle molecule needs neither a mass nor bonds to
                # identify its center. MDAnalysis unwrap() requires bonds even
                # for this case.
                self._cache['positions'] = self._atoms.positions[
                    self._single_site_order
                ]
            else:
                self._cache['positions'] = self._atoms.center_of_mass(
                    unwrap=True, compound=self.compound
                )
            self.__last_frame = self.universe.trajectory.frame
        return self._cache['positions']

    @property
    # @property  # type: ignore  # COMMENTED OUT: Decorator fails when MDAnalysis is not installed
    # @MDAnalysis.lib.util.cached('universe')  # TODO: Test if this caching decorator is necessary for performance
    def universe(self):
        # Manual caching implementation to replace MDAnalysis decorator
        if 'universe' not in self._cache:
            self._cache['universe'] = self._atoms.universe
        return self._cache['universe']


def get_bond_list_from_model_contributions(
    sec_method,
) -> list[tuple]:
    """
    Extracts a list of bonds from the ForceField.contributions in the provided method
    section.
    Returns:
        bond_list: List[tuple]
    """
    bond_list: list[tuple[int, ...]] = []
    if sec_method is None:
        return bond_list
    contributions = sec_method.contributions
    if contributions is None or len(contributions) == 0:
        return bond_list
    for contribution in contributions:
        if contribution.type != 'bond':
            continue
        pi = contribution.particle_indices
        if pi is None:
            continue
        if pi.ndim != 2 or pi.shape[1] != 2:
            continue
        bond_list.extend([tuple(indices) for indices in pi])
    return bond_list


def create_empty_universe(
    n_atoms: int,
    n_frames: int = 1,
    n_residues: int = 1,
    n_segments: int = 1,
    atom_resindex: np.ndarray | None = None,
    residue_segindex: np.ndarray | None = None,
    flag_trajectory: bool = False,
    flag_velocities: bool = False,
    flag_forces: bool = False,
    timestep: float | None = None,
) -> MDAUniverse | None:
    """Create a blank Universe

    This function was adapted from the function empty() within the MDA class Universe().
    The only difference is that the Universe() class is imported directly here, whereas in the
    original function is passed as a function argument, since the function there is a class method.

    Useful for building a Universe without requiring existing files,
    for example for system building.

    If `flag_trajectory` is set to True, a
    :class:`MDAnalysis.coordinates.memory.MemoryReader` will be
    attached to the Universe.

    Parameters
    ----------
    n_atoms: int
      number of Atoms in the Universe
    n_residues: int, default 1
      number of Residues in the Universe, defaults to 1
    n_segments: int, default 1
      number of Segments in the Universe, defaults to 1
    atom_resindex: array like, optional
      mapping of atoms to residues, e.g. with 6 atoms,
      `atom_resindex=[0, 0, 1, 1, 2, 2]` would put 2 atoms
      into each of 3 residues.
    residue_segindex: array like, optional
      mapping of residues to segments
    flag_trajectory: bool, optional
      if True, attaches a :class:`MDAnalysis.coordinates.memory.MemoryReader`
      allowing coordinates to be set and written.  Default is False
    flag_velocities: bool, optional
      include velocities in the :class:`MDAnalysis.coordinates.memory.MemoryReader`
    flag_forces: bool, optional
      include forces in the :class:`MDAnalysis.coordinates.memory.MemoryReader`

    Returns
    -------
    MDAnalysis.Universe object

    Examples
    --------
    For example to create a new Universe with 6 atoms in 2 residues, with
    positions for the atoms and a mass attribute:

    >>> u = mda.Universe.empty(6, 2,
                                atom_resindex=np.array([0, 0, 0, 1, 1, 1]),
                                flag_trajectory=True,
            )
    >>> u.add_TopologyAttr('masses')

    .. versionadded:: 0.17.0
    .. versionchanged:: 0.19.0
        The attached Reader when flag_trajectory=True is now a MemoryReader
    .. versionchanged:: 1.0.0
        Universes can now be created with 0 atoms
    """
    if not _check_package_dependency('MDAnalysis', 'create_empty_universe', 'md'):
        return None

    if not n_atoms:
        n_residues = 0
        n_segments = 0

    if atom_resindex is None:
        LOGGER.warning(
            'Residues specified but no atom_resindex given.  '
            'All atoms will be placed in first Residue.',
        )

    if residue_segindex is None:
        LOGGER.warning(
            'Segments specified but no residue_segindex given.  '
            'All residues will be placed in first Segment',
        )

    topology = Topology(
        n_atoms,
        n_residues,
        n_segments,
        atom_resindex=atom_resindex,
        residue_segindex=residue_segindex,
    )

    universe = Universe(topology)

    if flag_trajectory:
        coords = np.zeros((n_frames, n_atoms, 3), dtype=np.float32)
        vels = np.zeros_like(coords) if flag_velocities else None
        forces = np.zeros_like(coords) if flag_forces else None

        # grab and attach a MemoryReader
        universe.trajectory = get_reader_for(coords)(
            coords,
            order='fac',
            n_atoms=n_atoms,
            velocities=vels,
            forces=forces,
            dt=timestep,
        )

    return universe


def resolve_trajectory_definition(
    model_system: ModelSystem,
    configurations: Sequence[Configuration],
    logger: BoundLogger,
) -> SystemDefinition | None:
    """Return the common root definition linked by the trajectory frames."""
    if not configurations:
        logger.warning('No configurations found. Cannot reconstruct trajectory.')
        return None

    root_ids = {id(definition) for definition in model_system.system_definitions}
    topology = None
    for frame_index, configuration in enumerate(configurations):
        try:
            definition = configuration.system_definition
            if definition is not None:
                definition = definition.m_resolved()
        except MetainfoReferenceError as error:
            logger.warning(
                'Cannot resolve the system definition of a trajectory frame.',
                frame_index=frame_index,
                reason=str(error),
            )
            return None
        if definition is None:
            logger.warning(
                'Trajectory frame has no linked system definition.',
                frame_index=frame_index,
            )
            return None
        if id(definition) not in root_ids:
            logger.warning(
                'Trajectory frame does not link to a root definition of this ModelSystem.',
                frame_index=frame_index,
            )
            return None
        if topology is not None and definition is not topology:
            logger.warning(
                'Trajectory frames link to different system definitions. '
                'Skipping fixed-topology MD analyses.',
                frame_index=frame_index,
            )
            return None
        topology = definition
    return topology


def _trajectory_velocities(
    configurations: Sequence[Configuration], frame_shape: tuple[int, int]
) -> np.ndarray | None:
    """Return velocities in angstrom/ps only for a complete trajectory channel."""
    frame_velocities = [frame.velocities for frame in configurations]
    if all(values is None for values in frame_velocities):
        return None

    # Match the dtype used by the MDAnalysis MemoryReader.
    velocities = np.empty((len(configurations), *frame_shape), dtype=np.float32)
    for frame_index, values in enumerate(frame_velocities):
        if values is None:
            LOGGER.warning(
                'Trajectory velocities are incomplete. Omitting velocities from MDA universe.',
                frame_index=frame_index,
            )
            return None
        if values.shape != frame_shape:
            LOGGER.warning(
                'Trajectory frame has an invalid velocities shape. Omitting velocities from MDA universe.',
                frame_index=frame_index,
                expected_shape=frame_shape,
                actual_shape=values.shape,
            )
            return None
        with np.errstate(over='ignore'):
            velocities[frame_index] = values.to(
                ureg.angstrom / ureg.picosecond
            ).magnitude
        if not np.isfinite(velocities[frame_index]).all():
            LOGGER.warning(
                'Trajectory frame has non-finite velocities after conversion. Omitting velocities from MDA universe.',
                frame_index=frame_index,
            )
            return None
    return velocities


def archive_to_universe(
    archive,
    method_index: int = -1,
) -> MDAUniverse | None:
    """Reconstruct an MDAnalysis universe for molecular trajectory analyses.

    All analyzed configurations must link to the same root ``SystemDefinition``
    of the simulation. The definition must have ``n_particles`` and one
    ``particle_states`` entry per particle. Every configuration must provide
    finite positions of shape ``(n_particles, 3)``. An invalid frame prevents
    reconstruction rather than being dropped or filled with substitute positions.
    Velocities are included only if every frame supplies finite velocities of
    that shape. Otherwise the universe contains positions but no velocities.

    Its optional subsystem hierarchy is interpreted as molecule groups, molecules,
    monomer groups, and monomers. Each section in that hierarchy must provide a
    one-dimensional ``particle_indices`` array of zero-based *global* particle
    indices. Groups and their children must cover the same particles without
    overlapping siblings. Invalid membership is logged and returns ``None``.

    Particles retain their global order in the universe. Each molecule group
    becomes a segment; each monomer becomes a residue, or a molecule becomes one
    residue if it has no monomers. Residues are numbered in hierarchy traversal
    order, not sorted by particle index. Their ``molnums`` identify parent molecule
    instances, so residue order does not determine molecule membership. Without a
    hierarchy, all particles form one residue. The universe is an in-memory view
    for analysis; this function does not modify the archive.

    Parameters
    ----------
    archive : EntryArchive
        Simulation archive containing the topology, frames, and optional method.
    method_index : int, default -1
        Index of the ``model_method`` used to resolve particle parameters and
        fallback bonds; the last method is used by default.

    Returns
    -------
    MDAnalysis.Universe or None
        Universe with trajectory frames, particle attributes, residue and molecule
        membership, and available bonds; ``None`` if required data or links are
        missing, the topology changes between frames, or the hierarchy is invalid.

    Notes
    -----
    ``resids`` and ``resnums`` are one-based residue ordinals, while ``molnums``
    are zero-based molecule ordinals; none are source molecule identifiers.
    Positions and velocities are converted to angstrom and angstrom/picosecond,
    masses to amu, and charges to elementary charge. Box reconstruction currently
    uses only the diagonal lattice-vector components and right angles.

    Examples
    --------
    >>> universe = archive_to_universe(archive)
    >>> if universe is not None:
    ...     molecule_ids = universe.atoms.molnums
    """
    trajectory = _archive_to_universe_with_definition(archive, method_index)
    return trajectory.universe if trajectory is not None else None


@dataclass(frozen=True)
class _UniverseWithDefinition:
    universe: MDAUniverse
    definition: SystemDefinition


def _archive_to_universe_with_definition(
    archive, method_index: int = -1
) -> _UniverseWithDefinition | None:
    """Reconstruct the universe and retain the definition used to build it."""
    if not _check_package_dependency('MDAnalysis', 'archive_to_universe', 'md'):
        return None

    if archive.data:
        try:
            data = archive.data
            model_system = data.model_system
            sec_system = model_system.configurations
            sec_method = data.model_method[method_index] if data.model_method else None

        except Exception:
            LOGGER.warning('Archive can not be read.')
            return None
    else:
        LOGGER.warning(
            'No data section found in archive. Cannot build the MDA universe.'
        )
        return None

    sec_system_top = resolve_trajectory_definition(model_system, sec_system, LOGGER)
    if sec_system_top is None:
        return None
    sec_particles_group = sec_system_top.sub_systems
    n_atoms = sec_system_top.get('n_particles')
    if n_atoms is None:
        LOGGER.warning('No atoms found in the archive. Cannot build the MDA universe.')
        return None
    particle_states = sec_system_top.particle_states
    if not particle_states:
        LOGGER.warning(
            'No particle_states found in topology system. Cannot build MDA universe.'
        )
        return None
    if len(particle_states) != n_atoms:
        LOGGER.warning(
            'Particle-state count does not match n_particles. Cannot build MDA universe.'
        )
        return None
    particle_names = [ps.label for ps in particle_states]
    particle_types = [
        (ps.bead_symbol if isinstance(ps, CGBeadState) else ps.chemical_symbol) or 'CGX'
        for ps in particle_states
    ]

    _ppc = (
        next(
            (
                ns
                for ns in (sec_method.numerical_settings or [])
                if isinstance(ns, ParticleParametersContainer)
            ),
            None,
        )
        if sec_method is not None
        else None
    )

    # Build two lookup tables:
    # - _pp_by_ps_id: species_scope-based (authoritative after normalization)
    # - _pp_by_type: particle_type string match (fallback when species_scope not yet resolved)
    _pp_by_ps_id: dict[int, Any] = {}
    _pp_by_type: dict[str, Any] = {}

    if _ppc is not None:
        for pp in _ppc.particle_parameters or []:
            for ps_ref in pp.species_scope or []:
                _pp_by_ps_id[id(ps_ref)] = pp
            if pp.particle_type is not None:
                _pp_by_type[pp.particle_type] = pp

    _masses_list: list[Any] = []
    _charges_list: list[Any] = []
    _missing_masses = 0
    _missing_charges = 0
    for ps in particle_states:
        pp = _pp_by_ps_id.get(id(ps)) or _pp_by_type.get(ps.label)
        if ps.mass is not None:
            _masses_list.append(
                ureg.convert(ps.mass.magnitude, ps.mass.units, ureg.amu)
            )
        elif pp is not None and pp.effective_mass is not None:
            _masses_list.append(
                ureg.convert(
                    pp.effective_mass.magnitude, pp.effective_mass.units, ureg.amu
                )
            )
        else:
            _missing_masses += 1
            symbol = (
                ps.bead_symbol if isinstance(ps, CGBeadState) else ps.chemical_symbol
            ) or 'CGX'
            ase_mass = (
                ase.data.atomic_masses[ase.data.atomic_numbers.get(symbol, 0)]
                if symbol is not None
                else 0.0
            )
            _masses_list.append(ase_mass)
        if pp is not None and pp.partial_charge is not None:
            _charges_list.append(
                ureg.convert(
                    pp.partial_charge.magnitude, pp.partial_charge.units, ureg.e
                )
            )
        else:
            _missing_charges += 1
            _charges_list.append(0.0)
    if _missing_masses:
        LOGGER.warning(
            '%d particle(s) missing mass; atomic particles fall back to ASE defaults, '
            'CG particles default to 0.0.',
            _missing_masses,
        )
    if _missing_charges:
        LOGGER.warning(
            '%d particle(s) missing charge; defaulting to 0.0.', _missing_charges
        )

    masses = np.array(_masses_list)
    charges = np.array(_charges_list)

    system_times = [
        out.time
        for out in (archive.data.outputs or [])
        if isinstance(out, TrajectoryOutputs) and out.time is not None
    ]
    n_frames = len(sec_system)

    molecule_groups = sec_particles_group or []
    n_segments = len(molecule_groups)

    def _label(obj):
        return obj.name if obj.name is not None else obj.branch_label

    def _sub_objs(obj):
        subs = obj.sub_systems
        return subs if subs is not None else []

    def _indices(section: SystemDefinition) -> np.ndarray:
        indices = section.particle_indices
        if indices is None:
            raise ValueError(f'{_label(section)} has no particle indices')
        indices = np.asarray(indices)
        if (
            indices.ndim != 1
            or len(indices) == 0
            or not np.issubdtype(indices.dtype, np.integer)
            or np.any(indices < 0)
            or np.any(indices >= n_atoms)
            or len(np.unique(indices)) != len(indices)
        ):
            raise ValueError(f'{_label(section)} has invalid particle indices')
        return indices

    atom_resindex = np.empty(n_atoms, dtype=int)
    residue_segindex: list[int] = []
    residue_molnums: list[int] = []
    residue_moltypes: list[str] = []
    resnames: list[str] = []

    def _append_residue(
        indices: np.ndarray,
        segment_index: int,
        molecule_index: int,
        moltype: str,
        resname: str,
    ) -> None:
        atom_resindex[indices] = len(resnames)
        residue_segindex.append(segment_index)
        residue_molnums.append(molecule_index)
        residue_moltypes.append(moltype)
        resnames.append(resname)

    assigned_residues = np.zeros(n_atoms, dtype=bool)
    assigned_molecules = np.zeros(n_atoms, dtype=bool)
    assigned_groups = np.zeros(n_atoms, dtype=bool)
    n_molecules = 0
    try:
        for group_index, group in enumerate(molecule_groups):
            group_indices = _indices(group)
            if np.any(assigned_groups[group_indices]):
                raise ValueError('molecule groups overlap')
            assigned_groups[group_indices] = True
            group_atoms = set(group_indices.tolist())
            for molecule in _sub_objs(group):
                molecule_indices = _indices(molecule)
                molecule_atoms = set(molecule_indices.tolist())
                if not molecule_atoms <= group_atoms:
                    raise ValueError('molecule is outside its group')
                if np.any(assigned_molecules[molecule_indices]):
                    raise ValueError('molecules overlap')
                assigned_molecules[molecule_indices] = True

                monomer_groups = _sub_objs(molecule)
                for monomer_group in monomer_groups:
                    monomer_group_indices = _indices(monomer_group)
                    monomer_group_atoms = set(monomer_group_indices.tolist())
                    if not monomer_group_atoms <= molecule_atoms:
                        raise ValueError('monomer group is outside its molecule')
                    assigned_monomer_atoms: set[int] = set()
                    for monomer in _sub_objs(monomer_group):
                        monomer_indices = _indices(monomer)
                        monomer_atoms = set(monomer_indices.tolist())
                        if not monomer_atoms <= monomer_group_atoms:
                            raise ValueError('monomer is outside its group')
                        assigned_monomer_atoms.update(monomer_atoms)
                        if np.any(assigned_residues[monomer_indices]):
                            raise ValueError('monomers overlap')
                        assigned_residues[monomer_indices] = True
                        _append_residue(
                            monomer_indices,
                            group_index,
                            n_molecules,
                            _label(molecule),
                            _label(monomer),
                        )
                    if assigned_monomer_atoms != monomer_group_atoms:
                        raise ValueError('monomer group has uncovered particles')
                if not monomer_groups:
                    if np.any(assigned_residues[molecule_indices]):
                        raise ValueError('molecule residues overlap')
                    assigned_residues[molecule_indices] = True
                    _append_residue(
                        molecule_indices,
                        group_index,
                        n_molecules,
                        _label(molecule),
                        _label(molecule),
                    )
                if np.any(~assigned_residues[molecule_indices]):
                    raise ValueError('molecule has uncovered particles')
                n_molecules += 1
            if np.any(~assigned_molecules[group_indices]):
                raise ValueError('molecule group has uncovered particles')
        if molecule_groups and np.any(~assigned_groups):
            raise ValueError('molecule groups do not cover all particles')
    except ValueError as error:
        LOGGER.warning(
            'Invalid molecular hierarchy. Cannot build MDA universe.',
            reason=str(error),
        )
        return None

    # A system without a molecular hierarchy retains the existing fallback.
    if not molecule_groups:
        _append_residue(np.arange(n_atoms), 0, 0, 'System', 'System')

    n_residues = len(resnames)

    # Get the required positions and the box dimensions.
    expected_position_shape = (int(n_atoms), 3)
    positions = np.empty((n_frames, *expected_position_shape))
    dimensions = np.zeros(shape=(n_frames, 6))
    for frame_ind, frame in enumerate(sec_system):
        positions_frame = frame.positions
        if positions_frame is None:
            LOGGER.warning(
                'Trajectory frame has no positions. Cannot build MDA universe.',
                frame_index=frame_ind,
            )
            return None
        if positions_frame.shape != expected_position_shape:
            LOGGER.warning(
                'Trajectory frame has an invalid positions shape. Cannot build MDA universe.',
                frame_index=frame_ind,
                expected_shape=expected_position_shape,
                actual_shape=positions_frame.shape,
            )
            return None
        frame_positions = positions_frame.to(ureg.angstrom).magnitude
        if not np.isfinite(frame_positions).all():
            LOGGER.warning(
                'Trajectory frame has non-finite positions. Cannot build MDA universe.',
                frame_index=frame_ind,
            )
            return None
        positions[frame_ind] = frame_positions

        latt_vec_tmp = frame.lattice_vectors
        if latt_vec_tmp is not None:
            length_conversion = ureg.convert(1.0, latt_vec_tmp.units, ureg.angstrom)
            dimensions[frame_ind] = [
                latt_vec_tmp.magnitude[0][0] * length_conversion,
                latt_vec_tmp.magnitude[1][1] * length_conversion,
                latt_vec_tmp.magnitude[2][2] * length_conversion,
                90,
                90,
                90,
            ]  # TODO: extend to non-cubic boxes

    velocities = _trajectory_velocities(sec_system, expected_position_shape)

    # get the bonds  # TODO extend to multiple storage options for interactions
    _bond_list = sec_system_top.bond_list
    if _bond_list is not None and len(_bond_list) > 0:
        bonds = [tuple(bond) for bond in _bond_list]
    else:
        bonds = get_bond_list_from_model_contributions(sec_method)

    # get the system times
    system_timestep = 1.0 * ureg.picosecond

    def approx(a, b, rel_tol=1e-09, abs_tol=0.0):
        return abs(a - b) <= max(rel_tol * max(abs(a), abs(b)), abs_tol)

    if len(system_times) > 1:
        time_steps = [
            system_times[i_time] - system_times[i_time - 1]
            for i_time in range(1, len(system_times))
        ]
        if all(approx(time_steps[0], time_step) for time_step in time_steps):
            system_timestep = (
                ureg.convert(
                    time_steps[0].magnitude, time_steps[0].units, ureg.picosecond
                )
                * ureg.picosecond
            )
        else:
            LOGGER.warning(
                'System times are not equally spaced. Cannot set system times in MDA '
                'universe. MDA universe will contain non-physical times and timestep.'
            )
    else:
        try:
            method = archive.workflow2.method
            dt = method.integration_timestep
            freq = method.coordinate_save_frequency
            if dt is None or freq is None or freq <= 0:
                raise ValueError('No valid integration timestep and save frequency')
            system_timestep = dt * freq
        except Exception:
            LOGGER.warning(
                'Could not determine a timestep from frame times or workflow '
                'method; using the default 1 ps for the MDAnalysis trajectory.'
            )

    if not hasattr(system_timestep, 'to'):
        system_timestep = system_timestep * ureg.picosecond
    else:
        system_timestep = system_timestep.to(ureg.picosecond)

    # create the Universe
    metainfo_universe = create_empty_universe(
        n_atoms,
        n_frames=n_frames,
        n_residues=n_residues,
        n_segments=n_segments,
        atom_resindex=np.array(atom_resindex),
        residue_segindex=np.array(residue_segindex),
        flag_trajectory=True,
        flag_velocities=velocities is not None,
        timestep=system_timestep.magnitude,
    )

    # set the positions and velocities
    for frame_ind, frame in enumerate(metainfo_universe.trajectory):
        metainfo_universe.atoms.positions = positions[frame_ind]
        if velocities is not None:
            metainfo_universe.atoms.velocities = velocities[frame_ind]

    # add the atom attributes
    metainfo_universe.add_TopologyAttr('name', particle_names)
    metainfo_universe.add_TopologyAttr('type', particle_types)
    metainfo_universe.add_TopologyAttr('mass', masses)
    metainfo_universe.add_TopologyAttr('charge', charges)
    if n_segments != 0:
        segids = [_label(mol_group) for mol_group in molecule_groups]
        metainfo_universe.add_TopologyAttr('segids', segids)
    if n_residues != 0:
        metainfo_universe.add_TopologyAttr('resnames', resnames)
        metainfo_universe.add_TopologyAttr('resids', np.arange(n_residues) + 1)
        metainfo_universe.add_TopologyAttr('resnums', np.arange(n_residues) + 1)
    if len(residue_molnums) > 0:
        metainfo_universe.add_TopologyAttr('molnums', residue_molnums)
    if len(residue_moltypes) > 0:
        metainfo_universe.add_TopologyAttr('moltypes', residue_moltypes)

    # add the box dimensions
    for frame_ind, frame in enumerate(metainfo_universe.trajectory):
        metainfo_universe.atoms.dimensions = dimensions[frame_ind]

    # add the bonds
    if bonds is not None:
        if hasattr(metainfo_universe, 'bonds'):
            LOGGER.warning('archive_to_universe() failed, universe already has bonds.')
            return None
        metainfo_universe.add_TopologyAttr('bonds', bonds)

    return _UniverseWithDefinition(metainfo_universe, sec_system_top)


def _molecule_bonds_are_connected(atoms) -> bool:
    """Check that each multi-site molecule can be unwrapped on its own."""
    molnums = np.asarray(atoms.molnums)
    molecule_ids, counts = np.unique(molnums, return_counts=True)
    if np.all(counts == 1):
        return True

    try:
        bonds = atoms.universe.bonds.indices
    except NoDataError:
        LOGGER.warning('Skipping multi-site molecular analysis without bonds.')
        return False

    selected_indices = set(atoms.indices.tolist())
    all_molnums = atoms.universe.atoms.molnums
    neighbors: dict[int, set[int]] = {int(index): set() for index in atoms.indices}
    for first, second in bonds:
        first, second = int(first), int(second)
        if first not in selected_indices and second not in selected_indices:
            continue
        if all_molnums[first] != all_molnums[second]:
            LOGGER.warning('Skipping molecular analysis with cross-molecule bonds.')
            return False
        # Bonds to excluded massless virtual sites do not affect the COM.
        if first not in selected_indices or second not in selected_indices:
            continue
        neighbors[first].add(second)
        neighbors[second].add(first)

    for molecule_id, count in zip(molecule_ids, counts):
        if count == 1:
            continue
        members = set(atoms.indices[molnums == molecule_id].tolist())
        start = next(iter(members))
        visited = {start}
        pending = [start]
        while pending:
            for neighbor in neighbors[pending.pop()]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    pending.append(neighbor)
        if visited != members:
            LOGGER.warning('Skipping disconnected multi-site molecular analysis.')
            return False
    return True


def _get_molecular_bead_groups(
    universe: MDAUniverse | None, moltypes: list[str] | None = None
) -> dict[str, BeadGroup]:
    """
    Creates bead groups based on the molecular types as defined by the MDAnalysis
    universe.
    """
    if not _check_package_dependency('MDAnalysis', '_get_molecular_bead_groups', 'md'):
        return {}

    # Input validation
    if universe is None:
        LOGGER.warning(_log_missing_dependency('universe', 'beads'))
        return {}

    bead_groups: dict[str, BeadGroup] = {}
    atoms_moltypes = np.asarray(getattr(universe.atoms, 'moltypes', []))
    atoms_molnums = np.asarray(getattr(universe.atoms, 'molnums', []))
    if atoms_moltypes.shape != (universe.atoms.n_atoms,) or atoms_molnums.shape != (
        universe.atoms.n_atoms,
    ):
        LOGGER.warning('Skipping molecular analysis without molecule types and IDs.')
        return bead_groups
    all_ids, all_counts = np.unique(atoms_molnums, return_counts=True)
    molecule_sizes = dict(zip(all_ids.tolist(), all_counts.tolist()))
    if not moltypes:
        moltypes = np.unique(atoms_moltypes).tolist()
    for moltype in moltypes:
        # Avoid text-based selection parsing (e.g., `moltype water`) which can
        # fail for valid moltype values depending on tokenizer semantics.
        ags_by_moltype = universe.atoms[atoms_moltypes == moltype]
        if ags_by_moltype.n_atoms == 0:
            continue

        molecule_ids, inverse, counts = np.unique(
            ags_by_moltype.molnums, return_inverse=True, return_counts=True
        )
        if any(
            count != molecule_sizes[molecule_id]
            for molecule_id, count in zip(molecule_ids, counts)
        ):
            LOGGER.warning('Skipping molecular type with incomplete molecule IDs.')
            continue

        if np.any(counts > 1):
            try:
                masses = np.asarray(ags_by_moltype.masses)
            except NoDataError:
                LOGGER.warning('Skipping multi-site molecules without masses.')
                continue
            if not np.all(np.isfinite(masses)) or np.any(masses < 0):
                LOGGER.warning('Skipping multi-site molecules with invalid masses.')
                continue
            molecular_masses = np.bincount(
                inverse, weights=masses, minlength=len(molecule_ids)
            )
            if np.any(molecular_masses <= 0):
                LOGGER.warning('Skipping molecules without positive mass.')
                continue
            # Virtual sites contribute no mass to a COM and may not be bonded.
            # Remove them only after verifying the complete molecule IDs.
            physical_atoms = ags_by_moltype[masses > 0]
            if len(np.unique(physical_atoms.molnums)) != len(molecule_ids):
                LOGGER.warning('Skipping molecules without physical sites.')
                continue
            ags_by_moltype = physical_atoms
            if not _molecule_bonds_are_connected(ags_by_moltype):
                continue

        bead_groups[moltype] = BeadGroup(ags_by_moltype, compound='molecules')

    return bead_groups


def calc_molecular_rdf(
    universe: MDAUniverse | None,
    bead_groups: dict[str, BeadGroup],
    n_traj_split: int = 10,
    n_prune: int = 1,
    interval_indices=None,
    max_mols: int = 5000,
) -> MolecularRDFResults | dict[str, Any]:
    """
    Calculates the radial distribution functions between for each unique pair of
    molecule types as a function of their center of mass distance.

    Parameters
    ----------
    universe : MDAnalysis.Universe
        The MDAnalysis universe object.
    bead_groups : dict[str, BeadGroup]
        Precomputed bead groups for the universe.
    n_traj_split : int
        Number of intervals to split trajectory into for averaging.
    n_prune : int
        Pruning parameter for frames.
    interval_indices : list or None
        2D array specifying the groups of the n_traj_split intervals to be averaged.
    max_mols : int
        Maximum number of molecules per bead group for calculating the rdf, for efficiency purposes.
    """
    if not _check_package_dependency('MDAnalysis', 'calc_molecular_rdf', 'md'):
        return {}

    # TODO 5k default for max_mols was set after > 50k was giving problems. Should do further testing to see where the appropriate limit should be set.
    if bead_groups is None or not bead_groups:
        LOGGER.warning(_log_missing_dependency('bead_groups', 'RDF'))
        return {}

    if (
        not universe
        or not universe.trajectory
        or universe.trajectory[0].dimensions is None
    ):
        LOGGER.warning(_log_missing_dependency('universe', 'RDF'))
        return {}

    n_frames = universe.trajectory.n_frames
    if n_frames < n_traj_split:
        n_traj_split = 1
        frames_start = np.array([0])
        frames_end = np.array([n_frames])
        n_frames_split = np.array([n_frames])
        interval_indices = [[0]]
    else:
        run_len = int(n_frames / n_traj_split)
        frames_start = np.arange(n_traj_split) * run_len
        frames_end = frames_start + run_len
        frames_end[-1] = n_frames
        n_frames_split = frames_end - frames_start
        if np.sum(n_frames_split) != n_frames:
            LOGGER.error(
                'Something went wrong with input parameters in calc_molecular_rdf().'
                'Radial distribution functions will not be calculated.'
            )
            return {}
        if not interval_indices:
            interval_indices = [[i] for i in range(n_traj_split)]

    if not bead_groups:
        return bead_groups
    moltypes = list(bead_groups.keys())
    del_list = [
        i_moltype
        for i_moltype, moltype in enumerate(moltypes)
        if len(bead_groups[moltype].positions) > max_mols
    ]
    moltypes = np.delete(moltypes, del_list).tolist()

    min_box_dimension = np.min(universe.trajectory[0].dimensions[:3])
    max_rdf_dist = min_box_dimension / 2
    n_bins = 200
    n_smooth = 2

    rdf_results: dict[str, Any] = {}
    rdf_results['n_smooth'] = n_smooth
    rdf_results['n_prune'] = n_prune
    rdf_results['types'] = []
    rdf_results['variables_name'] = []
    rdf_results['bins'] = []
    rdf_results['value'] = []
    rdf_results['frame_start'] = []
    rdf_results['frame_end'] = []
    for i, moltype_i in enumerate(moltypes):
        for j, moltype_j in enumerate(moltypes):
            if j > i:
                continue
            elif (
                i == j and bead_groups[moltype_i].positions.shape[0] == 1
            ):  # skip if only 1 mol in group
                continue

            if i == j:
                exclusion_block = (1, 1)  # remove self-distance
            else:
                exclusion_block = None
            pair_type = f'{moltype_i}-{moltype_j}'
            rdf_results_interval: dict[str, Any] = {}
            rdf_results_interval['types'] = []
            rdf_results_interval['variables_name'] = []
            rdf_results_interval['bins'] = []
            rdf_results_interval['value'] = []
            rdf_results_interval['frame_start'] = []
            rdf_results_interval['frame_end'] = []
            for i_interval in range(n_traj_split):
                rdf_results_interval['types'].append(pair_type)
                rdf_results_interval['variables_name'].append(['distance'])
                rdf = MDA_RDF.InterRDF(
                    bead_groups[moltype_i],
                    bead_groups[moltype_j],
                    range=(0, max_rdf_dist),
                    exclusion_block=exclusion_block,
                    nbins=n_bins,
                ).run(frames_start[i_interval], frames_end[i_interval], n_prune)
                rdf_results_interval['frame_start'].append(frames_start[i_interval])
                rdf_results_interval['frame_end'].append(frames_end[i_interval])

                rdf_results_interval['bins'].append(
                    rdf.results.bins[int(n_smooth / 2) : -int(n_smooth / 2)]
                    * ureg.angstrom
                )
                rdf_results_interval['value'].append(
                    np.convolve(
                        rdf.results.rdf, np.ones((n_smooth,)) / n_smooth, mode='same'
                    )[int(n_smooth / 2) : -int(n_smooth / 2)]
                )

            flag_logging_error = False
            for interval_group in interval_indices:
                split_weights = n_frames_split[np.array(interval_group)] / np.sum(
                    n_frames_split[np.array(interval_group)]
                )
                if abs(np.sum(split_weights) - 1.0) > 1e-6:
                    flag_logging_error = True
                    continue
                rdf_values_avg = (
                    split_weights[0] * rdf_results_interval['value'][interval_group[0]]
                )
                for i_interval, interval in enumerate(interval_group[1:]):
                    if (
                        rdf_results_interval['types'][interval]
                        != rdf_results_interval['types'][interval - 1]
                    ):
                        flag_logging_error = True
                        continue
                    if (
                        rdf_results_interval['variables_name'][interval]
                        != rdf_results_interval['variables_name'][interval - 1]
                    ):
                        flag_logging_error = True
                        continue
                    if not (
                        rdf_results_interval['bins'][interval]
                        == rdf_results_interval['bins'][interval - 1]
                    ).all():
                        flag_logging_error = True
                        continue
                    rdf_values_avg += (
                        split_weights[i_interval + 1]
                        * rdf_results_interval['value'][interval]
                    )
                if flag_logging_error:
                    LOGGER.error(
                        'Something went wrong in calc_molecular_rdf(). Some interval groups were skipped.'
                    )
                rdf_results['types'].append(
                    rdf_results_interval['types'][interval_group[0]]
                )
                rdf_results['variables_name'].append(
                    rdf_results_interval['variables_name'][interval_group[0]]
                )
                rdf_results['bins'].append(
                    rdf_results_interval['bins'][interval_group[0]]
                )
                rdf_results['value'].append(rdf_values_avg)
                rdf_results['frame_start'].append(
                    int(rdf_results_interval['frame_start'][interval_group[0]])
                )
                rdf_results['frame_end'].append(
                    int(rdf_results_interval['frame_end'][interval_group[-1]])
                )

    return rdf_results


def _log_indices(first: int, last: int, num: int = 100):
    ls = np.logspace(0, np.log10(last - first + 1), num=num)
    return np.unique(np.int_(ls) - 1 + first)


def _correlation(function, positions: list[float]):
    iterator = iter(positions)
    start_frame = next(iterator)
    return map(lambda f: function(start_frame, f), chain([start_frame], iterator))


def _linear_fit(x_data: np.ndarray, y_data: np.ndarray) -> tuple[float, float]:
    """
    Performs a linear regression fit on the provided data.

    Args:
        x_data: Independent variable data (e.g., time values)
        y_data: Dependent variable data (e.g., mean squared displacement)

    Returns:
        tuple: (slope, r_value) where slope is the fitted slope and r_value is the
               Pearson correlation coefficient indicating quality of fit
    """
    linear_model = linregress(x_data, y_data)
    slope = linear_model.slope
    r_value = linear_model.rvalue
    return slope, r_value


def shifted_correlation_average(
    function: Callable,
    times: np.ndarray,
    positions: np.ndarray,
    index_distribution: Callable = _log_indices,
    correlation: Callable = _correlation,
    segments: int = 10,
    window: float = 0.5,
    skip: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Code adapted from MDevaluate module: https://github.com/mdevaluate/mdevaluate.git

    Calculate the time series for a correlation function.

    The times at which the correlation is calculated are determined automatically by the
    function given as ``index_distribution``. The default is a logarithmic distribution.

    The function has been edited so that the average is always calculated, i.e., average=True below.

    Args:
        function:   The function that should be correlated
        positions:     The coordinates of the simulation data
        index_distribution (opt.):
                    A function that returns the indices for which the timeseries
                    will be calculated
        correlation (function, opt.):
                    The correlation function
        segments (int, opt.):
                    The number of segments the time window will be shifted
        window (float, opt.):
                    The fraction of the simulation the time series will cover
        skip (float, opt.):
                    The fraction of the trajectory that will be skipped at the beginning,
                    if this is None the start index of the frames slice will be used,
                    which defaults to 0.
        counter (bool, opt.):
                    If True, returns length of frames (in general number of particles specified)
        average (bool, opt.):
                    If True,
    Returns:
        tuple:
            A list of length N that contains the indices of the frames at which
            the time series was calculated and a numpy array of shape (segments, N)
            that holds the (non-averaged) correlation data

            if has_counter == True: adds number of counts to output tuple.
                                    if average is returned it will be weighted.

    Example:
        Calculating the mean square displacement of a coordinates object named ``coords``:

        >>> indices, data = shifted_correlation(msd, coords)
    """
    if window + skip >= 1:
        LOGGER.warning(
            'Invalid parameters for shifted_correlation(), resetting to defaults.',
        )
        window = 0.5
        skip = 0

    start_frames = np.unique(
        np.linspace(
            len(positions) * skip,
            len(positions) * (1 - window),
            num=segments,
            endpoint=False,
            dtype=int,
        )
    )
    num_frames = int(len(positions) * (window))

    idx = index_distribution(0, num_frames)

    def correlate(start_frame):
        shifted_idx = idx + start_frame
        return correlation(function, map(positions.__getitem__, shifted_idx))

    correlation_times = np.array([times[i] for i in idx]) - times[0]

    result: np.ndarray
    for i_start_frame, start_frame in enumerate(start_frames):
        if i_start_frame == 0:
            result = np.array(list(correlate(start_frame)))
        else:
            result += np.array(list(correlate(start_frame)))
    result = np.array(result)
    result = result / len(start_frames)

    return correlation_times, result


def calc_molecular_msd(
    universe: MDAUniverse | None,
    bead_groups: dict[str, BeadGroup],
    max_mols: int = 5000,
) -> MolecularMSDResults | dict[str, Any]:
    """
    Calculates the mean squared displacement for the center of mass of each
    molecule type.

    Parameters
    ----------
    universe : MDAnalysis.Universe
        The MDAnalysis universe object.
    bead_groups : dict[str, BeadGroup]
        Precomputed bead groups for the universe.
    max_mols : int
        Maximum number of molecules per bead group for calculating the msd, for efficiency purposes.
    """
    if not _check_package_dependency('MDAnalysis', 'calc_molecular_msd', 'md'):
        return {}

    def parse_jumps(universe, selection):  # TODO Add output declaration
        """
        See __get_nojump_positions().
        """
        __ = universe.trajectory[0]
        prev = np.array(selection.positions)
        box = universe.trajectory[0].dimensions[:3]
        sparse_data = namedtuple('SparseData', ['data', 'row', 'col'])  # type: ignore[name-match]
        jump_data = (
            sparse_data(data=array('b'), row=array('l'), col=array('l')),
            sparse_data(data=array('b'), row=array('l'), col=array('l')),
            sparse_data(data=array('b'), row=array('l'), col=array('l')),
        )

        for i_frame, _ in enumerate(universe.trajectory[1:]):
            curr = np.array(selection.positions)
            delta = ((curr - prev) / box).round().astype(np.int8)
            prev = np.array(curr)
            for d in range(3):
                (col,) = np.where(delta[:, d] != 0)
                jump_data[d].col.extend(col)
                jump_data[d].row.extend([i_frame] * len(col))
                jump_data[d].data.extend(delta[col, d])

        return jump_data

    def generate_nojump_matrices(universe, selection):  # TODO Add output declaration
        """
        See __get_nojump_positions().
        """
        jump_data = parse_jumps(universe, selection)
        n_frames = len(universe.trajectory)
        n_atoms = selection.positions.shape[0]

        nojump_matrices = tuple(
            sparse.csr_matrix(
                (np.array(m.data), (m.row, m.col)), shape=(n_frames, n_atoms)
            )
            for m in jump_data
        )
        return nojump_matrices

    def get_nojump_positions(universe, selection) -> np.ndarray:
        """
        Unwraps the positions to create a continuous trajectory without jumps across periodic boundaries.
        """
        nojump_matrices = generate_nojump_matrices(universe, selection)
        box = universe.trajectory[0].dimensions[:3]

        nojump_positions = []
        for i_frame, __ in enumerate(universe.trajectory):
            delta = (
                np.array(
                    np.vstack([m[:i_frame, :].sum(axis=0) for m in nojump_matrices]).T
                )
                * box
            )
            nojump_positions.append(selection.positions - delta)

        return np.array(nojump_positions)

    def mean_squared_displacement(start: np.ndarray, current: np.ndarray) -> float:
        """
        Calculates mean square displacement between current and initial (start) coordinates.
        """
        vec = start - current
        return (vec**2).sum(axis=1).mean()

    if not bead_groups:
        LOGGER.warning(_log_missing_dependency('bead_groups', 'MSD'))
        return {}

    if (
        not universe
        or not universe.trajectory
        or universe.trajectory[0].dimensions is None
    ):
        LOGGER.warning(_log_missing_dependency('universe', 'MSD'))
        return {}

    n_frames = universe.trajectory.n_frames
    if n_frames < 50:
        LOGGER.warning(
            'At least 50 frames required to calculate molecular'
            ' mean squared displacements, skipping.',
        )
        return {}

    # TODO universe.trajectory.dt?
    dt = getattr(universe.trajectory, 'dt')
    if dt is None:
        LOGGER.warning(
            'Universe is missing time step, cannot calculate molecular'
            ' mean squared displacements, skipping.',
        )
        return {}
    times = np.arange(n_frames) * dt

    if bead_groups == {}:
        return bead_groups

    moltypes = [moltype for moltype in bead_groups.keys()]
    del_list = []
    has_large_groups = False
    has_errors = False

    if max_mols > MAX_MOLECULES_PERFORMANCE_WARNING:
        LOGGER.warning(
            f'Calculating mean squared displacements for more than {MAX_MOLECULES_PERFORMANCE_WARNING} molecules.'
            ' Expect long processing times!',
        )

    for i_moltype, moltype in enumerate(moltypes):
        if len(bead_groups[moltype].positions) > max_mols:
            has_large_groups = True
            try:
                # select max_mols nr. of rnd molecules from this moltype
                moltype_indices = bead_groups[moltype]._atoms.indices
                molnums = universe.atoms.molnums[moltype_indices]
                molnum_types = np.unique(molnums)
                molnum_types_rnd = np.sort(
                    np.random.choice(molnum_types, size=max_mols, replace=False)
                )
                ags_moltype_rnd = bead_groups[moltype]._atoms[
                    np.isin(molnums, molnum_types_rnd)
                ]
                bead_groups[moltype] = BeadGroup(ags_moltype_rnd, compound='molecules')
            except Exception:
                has_errors = True
                del_list.append(i_moltype)

    for index in sorted(del_list, reverse=True):
        del moltypes[index]

    if has_large_groups:
        LOGGER.warning(
            'Maximum number of molecules for calculating the msd has been reached.'
            ' Random selection used for calculation.'
        )
    if has_errors:
        LOGGER.warning(
            'Error in selecting random molecules for large group when calculating msd.'
            ' Some molecule types were skipped.'
        )

    msd_results: dict[str, Any] = {
        'direction': 'xyz',
        'value': [],
        'times': [],
        'diffusion_constant': [],
        'error_diffusion_constant': [],
    }
    for moltype in moltypes:
        positions = get_nojump_positions(universe, bead_groups[moltype])
        results = shifted_correlation_average(
            mean_squared_displacement, times, positions
        )
        if results:
            msd_results['value'].append(results[1])
            msd_results['times'].append(results[0])
            slope, r_value = _linear_fit(*results)
            # Calculate diffusion constant from slope using Einstein relation: D = slope / (2 * dim)
            diffusion_constant = slope * 1 / (2 * 3)  # dim=3 for 3D diffusion
            msd_results['diffusion_constant'].append(diffusion_constant)
            msd_results['error_diffusion_constant'].append(r_value)

    msd_results['types'] = moltypes
    msd_results['times'] = np.array(msd_results['times']) * ureg.picosecond
    msd_results['value'] = np.array(msd_results['value']) * ureg.angstrom**2
    msd_results['diffusion_constant'] = (
        np.array(msd_results['diffusion_constant']) * ureg.angstrom**2 / ureg.picosecond
    )
    msd_results['error_diffusion_constant'] = np.array(
        msd_results['error_diffusion_constant']
    )

    return msd_results


def calc_radius_of_gyration(
    universe: MDAUniverse | None, molecule_particle_indices: np.ndarray
) -> RadiusOfGyrationResults | dict[str, Any]:
    """
    Calculates the radius of gyration as a function of time for the particles 'molecule_particle_indices'.

    molecule_particle_indices : np.ndarray
        The indices of the particles corresponding to a single molecule for which the Rg will be calculated.
    """
    if not _check_package_dependency('MDAnalysis', 'calc_radius_of_gyration', 'md'):
        return {}

    if molecule_particle_indices is None or len(molecule_particle_indices) == 0:
        LOGGER.warning(
            _log_missing_dependency('molecule_particle_indices', 'radius of gyration')
        )
        return {}

    if (
        not universe
        or not universe.trajectory
        or universe.trajectory[0].dimensions is None
    ):
        LOGGER.warning(_log_missing_dependency('universe', 'radius of gyration'))
        return {}
    selection = ' '.join([str(i) for i in molecule_particle_indices])
    selection = f'index {selection}'
    molecule = universe.select_atoms(selection)
    rg_results: dict[str, Any] = {}
    rg_results['times'] = []
    rg_results['value'] = []
    time_unit = getattr(universe.trajectory.time, 'units', None)
    for __ in universe.trajectory:
        rg_results['times'].append(
            universe.trajectory.time.magnitude
            if time_unit
            else universe.trajectory.time
        )
        rg_results['value'].append(molecule.radius_of_gyration())
    rg_results['n_frames'] = len(rg_results['times'])
    rg_results['times'] = (
        np.array(rg_results['times']) * time_unit
        if time_unit
        else np.array(rg_results['times'])
    )
    rg_results['value'] = np.array(rg_results['value']) * ureg.angstrom

    return rg_results


def calc_molecular_rg(
    universe: MDAUniverse | None, system_hierarchy: MSection
) -> list[dict[str, Any]]:
    """
    Calculates the radius of gyration as a function of time for each polymer in the system.

    Returns a list of dictionaries containing RadiusOfGyrationResults data plus
    additional metadata (label, system_ref).
    """
    if not _check_package_dependency('MDAnalysis', 'calc_molecular_rg', 'md'):
        return []

    if universe is None:
        LOGGER.warning(
            _log_missing_dependency('universe', 'molecular radius of gyration')
        )
        return []
    if system_hierarchy is None or not system_hierarchy:
        LOGGER.warning(
            _log_missing_dependency('system_topology', 'molecular radius of gyration')
        )
        return []

    rg_results: list[dict[str, Any]] = []
    for molgroup in system_hierarchy:
        for i_mol, molecule in enumerate(molgroup.sub_systems or []):
            sec_monomer_groups = molecule.sub_systems
            group_type = (
                sec_monomer_groups[0].branch_label if sec_monomer_groups else None
            )
            if (
                group_type != 'monomer_group'
            ):  # TODO need a better way to identify polymers
                continue
            rg_result = calc_radius_of_gyration(universe, molecule.particle_indices)
            # Convert TypedDict to regular dict and add metadata
            result_dict: dict[str, Any] = dict(rg_result)
            result_dict['label'] = (
                (molecule.name if molecule.name is not None else molecule.branch_label)
                + '-index_'
                + str(i_mol)
            )
            result_dict['system_ref'] = molecule
            rg_results.append(result_dict)

    return rg_results


def get_molecules_from_bond_list(
    n_particles: int,
    bond_list: list[tuple],
    particle_types: list[str] = [],
    particles_typeid: array | None = None,
) -> list[dict[str, Any]]:
    """
    Returns a list of dictionaries with molecule info from each instance in the list of bonds.
    """
    if not _check_package_dependency('networkx', 'get_molecules_from_bond_list', 'md'):
        return []

    system_graph = networkx.empty_graph(n_particles)
    system_graph.add_edges_from([(i[0], i[1]) for i in bond_list])
    molecules = [
        system_graph.subgraph(c).copy()
        for c in networkx.connected_components(system_graph)
    ]
    molecule_info: list[dict[str, Any]] = []
    for mol in molecules:
        molecule_dict: dict[str, Any] = {}
        molecule_dict['indices'] = np.array(mol.nodes())
        molecule_dict['bonds'] = np.array(mol.edges())
        molecule_dict['type'] = 'molecule'
        molecule_dict['is_molecule'] = True
        if particles_typeid is None and len(particle_types) == n_particles:
            molecule_dict['names'] = [
                particle_types[int(x)]
                for x in sorted(np.array(molecule_dict['indices']))
            ]
        if particle_types is not None and particles_typeid is not None:
            molecule_dict['names'] = [
                particle_types[particles_typeid[int(x)]]
                for x in sorted(np.array(molecule_dict['indices']))
            ]
        molecule_info.append(molecule_dict)
    return molecule_info


def _is_same_molecule(mol_1: dict, mol_2: dict) -> bool:
    """
    Checks whether the 2 input molecule dictionary (see "get_molecules_from_bond_list()" above)
    represent the same molecule type, i.e., same particle types and corresponding bond connections.
    """

    def get_bond_list_dict(mol):
        mol_shift = np.min(mol['indices'])
        mol_bonds_shift = mol['bonds'] - mol_shift
        bond_list = [
            sorted((mol['names'][i], mol['names'][j])) for i, j in mol_bonds_shift
        ]
        bond_list_names, bond_list_counts = np.unique(
            bond_list, axis=0, return_counts=True
        )

        return {
            bond[0] + '-' + bond[1]: bond_list_counts[i_bond]
            for i_bond, bond in enumerate(bond_list_names)
        }

    if sorted(mol_1['names']) != sorted(mol_2['names']):
        return False

    bond_list_dict_1 = get_bond_list_dict(mol_1)
    bond_list_dict_2 = get_bond_list_dict(mol_2)

    return bond_list_dict_1 == bond_list_dict_2


def model_system_to_universe(system: Configuration, logger=None) -> MDAUniverse | None:
    """Returns an instance of mda.Universe from a NOMAD Atoms-section.

    Args:
        system: The atoms to transform
        logger: Optional logger (currently unused)

    Returns:
        A new mda.Universe created from the given data.
    """
    if not _check_package_dependency('MDAnalysis', 'model_system_to_universe', 'md'):
        return None

    n_atoms = len(system.positions)
    n_residues = 1
    atom_resindex = [0] * n_atoms
    residue_segindex = [0]

    universe = MDAnalysis.Universe.empty(
        n_atoms,
        n_residues=n_residues,
        atom_resindex=atom_resindex,
        residue_segindex=residue_segindex,
        trajectory=True,
    )

    # Add positions
    universe.atoms.positions = system.positions.to(ureg.angstrom).magnitude

    # Add atom attributes
    particle_names = system.labels
    universe.add_TopologyAttr('name', particle_names)
    universe.add_TopologyAttr('type', particle_names)
    universe.add_TopologyAttr('element', particle_names)

    # Add the box dimensions
    if system.lattice_vectors is not None:
        universe.atoms.dimensions = atomutils.cell_to_cellpar(
            system.lattice_vectors.to(ureg.angstrom).magnitude, degrees=True
        )

    return universe
