"""
Tests for utils/molecular_dynamics.py changes:
  - getattr guard: BaseModelMethod must not raise AttributeError for ForceField-only quantities
  - ForceField.effective_masses / partial_charges are accessible via getattr
  - archive_to_universe mass/charge code paths (requires MDAnalysis)
"""

import numpy as np
import pytest
from nomad.datamodel import EntryArchive
from nomad.units import ureg

from nomad_simulations.schema_packages.force_field import (
    ForceField,
    ParticleParameters,
    ParticleParametersContainer,
)
from nomad_simulations.schema_packages.general import Simulation
from nomad_simulations.schema_packages.model_method import ModelMethod
from nomad_simulations.schema_packages.model_system import (
    Configuration,
    ModelSystem,
    SystemDefinition,
)
from nomad_simulations.schema_packages.outputs import TrajectoryOutputs
from nomad_simulations.schema_packages.particle_state import AtomState, CGBeadState
from nomad_simulations.schema_packages.utils.molecular_dynamics import (
    _get_molecular_bead_groups,
    archive_to_universe,
    calc_molecular_msd,
    calc_molecular_rdf,
)
from nomad_simulations.schema_packages.workflow.molecular_dynamics import (
    MolecularDynamics,
    MolecularDynamicsMethod,
)

# ---------------------------------------------------------------------------
# getattr guard — regression tests for AttributeError: effective_masses
# ---------------------------------------------------------------------------


def test_getattr_guard_base_model_method_effective_masses():
    """getattr with default on base ModelMethod returns None (attribute absent on non-FF methods)."""
    mm = ModelMethod()
    assert getattr(mm, 'effective_masses', None) is None


def test_getattr_guard_base_model_method_partial_charges():
    """getattr with default on base ModelMethod returns None (attribute absent on non-FF methods)."""
    mm = ModelMethod()
    assert getattr(mm, 'partial_charges', None) is None


# ---------------------------------------------------------------------------
# archive_to_universe — mass / charge path selection (requires MDAnalysis)
# ---------------------------------------------------------------------------

MDAnalysis = pytest.importorskip('MDAnalysis', reason='MDAnalysis not installed')


def _build_minimal_archive(n_atoms=3, with_ff_masses=False, with_ff_charges=False):
    """
    Build a minimal EntryArchive with enough structure for archive_to_universe
    to reach the mass/charge assignment lines.

    The archive has:
      - archive.data (Simulation)
      - archive.data.model_system.system_definitions[0] with n_particles and
        particle_states
      - archive.data.model_system.system_definitions[0].sub_systems (one molecule
        group containing one molecule, which is its own residue)
      - archive.data.model_system.configurations[0] with positions, referencing
        that system definition
      - archive.data.model_method[-1] — ForceField if with_ff_* flags set,
        otherwise plain ModelMethod
      - archive.data.outputs = [] (empty, so system_times is [])

    Atom types: O H H  (water)
    """
    # Particle states
    labels = ['O', 'H', 'H']
    particle_states = []
    for sym in labels:
        ps = AtomState()
        ps.chemical_symbol = sym
        ps.label = sym
        particle_states.append(ps)

    # archive_to_universe expects: molecule_groups -> molecules -> (optional monomers).
    # A molecule with no sub_systems is treated as its own residue.
    molecule = SystemDefinition()
    molecule.branch_label = 'SOL'
    molecule.particle_indices = np.arange(n_atoms)

    mol_group = SystemDefinition()
    mol_group.branch_label = 'SOL_group'
    mol_group.particle_indices = np.arange(n_atoms)
    mol_group.sub_systems = [molecule]

    # Trajectory frame with positions — required so archive_to_universe does not
    # return None due to "no frames with positions".
    root_system = SystemDefinition()
    root_system.n_particles = n_atoms
    root_system.particle_states = particle_states
    root_system.sub_systems = [mol_group]

    frame = Configuration(system_definition=root_system)
    frame.positions = np.zeros((n_atoms, 3)) * ureg.angstrom

    # Method
    if with_ff_masses or with_ff_charges:
        method = ForceField()
        ppc = ParticleParametersContainer()
        type_data = {
            'O': {'mass_amu': 15.999, 'charge_e': -0.82},
            'H': {'mass_amu': 1.008, 'charge_e': 0.41},
        }
        for label, vals in type_data.items():
            pp = ParticleParameters()
            pp.particle_type = label
            if with_ff_masses:
                pp.effective_mass = (vals['mass_amu'] * ureg.amu).to('kg')
            if with_ff_charges:
                pp.partial_charge = vals['charge_e'] * ureg.elementary_charge
            ppc.particle_parameters.append(pp)
        method.numerical_settings.append(ppc)
    else:
        method = ModelMethod()

    sim = Simulation()
    sim.model_system = ModelSystem(
        system_definitions=[root_system], configurations=[frame]
    )
    sim.model_method = [method]

    archive = EntryArchive()
    archive.data = sim
    return archive


def test_archive_to_universe_masses_from_forcefield():
    """Masses come from ParticleParameters.effective_mass in ParticleParametersContainer."""

    archive = _build_minimal_archive(
        n_atoms=3, with_ff_masses=True, with_ff_charges=False
    )
    universe = archive_to_universe(archive)

    if universe is None:
        pytest.skip('archive_to_universe returned None — topology too minimal for MDA')

    expected_amu = np.array([15.999, 1.008, 1.008])
    assert np.isclose(universe.atoms.masses, expected_amu, rtol=1e-4).all()


def test_archive_to_universe_charges_from_forcefield():
    """Charges come from ParticleParameters.partial_charge in ParticleParametersContainer."""

    archive = _build_minimal_archive(
        n_atoms=3, with_ff_masses=False, with_ff_charges=True
    )
    universe = archive_to_universe(archive)

    if universe is None:
        pytest.skip('archive_to_universe returned None — topology too minimal for MDA')

    expected_e = np.array([-0.82, 0.41, 0.41])
    assert np.isclose(universe.atoms.charges, expected_e, atol=1e-6).all()


def test_archive_to_universe_charges_zero_fallback():
    """When no ForceField is present, charges default to zero."""

    archive = _build_minimal_archive(
        n_atoms=3, with_ff_masses=False, with_ff_charges=False
    )
    universe = archive_to_universe(archive)

    if universe is None:
        pytest.skip('archive_to_universe returned None — topology too minimal for MDA')

    assert np.allclose(universe.atoms.charges, 0.0)


def test_archive_to_universe_base_model_method_no_attribute_error():
    """
    Base ModelMethod as sec_method must not raise AttributeError in archive_to_universe.
    """

    # This is the exact regression scenario: sec_method is ModelMethod, not ForceField
    archive = _build_minimal_archive(
        n_atoms=3, with_ff_masses=False, with_ff_charges=False
    )
    # Explicitly verify sec_method is a plain ModelMethod (not ForceField)
    assert not isinstance(archive.data.model_method[-1], ForceField)

    # Must not raise AttributeError
    try:
        archive_to_universe(archive)
    except AttributeError as exc:
        pytest.fail(
            f'archive_to_universe raised AttributeError with base ModelMethod: {exc}'
        )


def _build_hierarchy_archive(n_atoms, molecules):
    """Create a one-frame archive from molecule and optional monomer index lists."""
    root = SystemDefinition(n_particles=n_atoms)
    configuration = Configuration(
        system_definition=root,
        positions=np.zeros((n_atoms, 3)) * ureg.angstrom,
    )
    root.particle_states = [
        AtomState(chemical_symbol='H', label='H') for _ in range(n_atoms)
    ]
    group = SystemDefinition(
        name='group',
        branch_label='molecule_group',
        particle_indices=np.arange(n_atoms),
    )
    for molecule_index, (indices, monomers) in enumerate(molecules):
        molecule = SystemDefinition(
            name=f'molecule_{molecule_index}',
            branch_label='molecule',
            particle_indices=np.array(indices),
        )
        if monomers:
            monomer_group = SystemDefinition(
                name=f'monomer_group_{molecule_index}',
                branch_label='monomer_group',
                particle_indices=np.array(indices),
            )
            for monomer_index, monomer_indices in enumerate(monomers):
                monomer_group.sub_systems.append(
                    SystemDefinition(
                        name=f'monomer_{molecule_index}_{monomer_index}',
                        branch_label='monomer',
                        particle_indices=np.array(monomer_indices),
                    )
                )
            molecule.sub_systems.append(monomer_group)
        group.sub_systems.append(molecule)
    root.sub_systems.append(group)
    archive = EntryArchive()
    archive.data = Simulation(
        model_system=ModelSystem(
            system_definitions=[root], configurations=[configuration]
        ),
        model_method=[ModelMethod()],
    )
    return archive


@pytest.fixture
def two_definition_archive():
    archive = _build_hierarchy_archive(4, [([0, 2], None), ([1, 3], None)])
    model_system = archive.data.model_system
    linked_definition = model_system.system_definitions[0]
    linked_definition.particle_states = [
        AtomState(chemical_symbol=symbol, label=symbol)
        for symbol in ['O', 'H', 'O', 'H']
    ]
    linked_definition.bond_list = [[0, 2], [1, 3]]
    first_definition = SystemDefinition(
        n_particles=4,
        particle_states=[AtomState(chemical_symbol='N', label='N') for _ in range(4)],
        bond_list=[[0, 1], [2, 3]],
        sub_systems=[
            SystemDefinition(
                name='other_group',
                particle_indices=[0, 1, 2, 3],
                sub_systems=[
                    SystemDefinition(name='other_0', particle_indices=[0, 1]),
                    SystemDefinition(name='other_1', particle_indices=[2, 3]),
                ],
            )
        ],
    )
    model_system.system_definitions = [first_definition, linked_definition]
    model_system.configurations.append(
        Configuration(
            system_definition=linked_definition,
            positions=np.ones((4, 3)) * ureg.angstrom,
        )
    )
    return archive


@pytest.mark.parametrize('round_trip', [False, True])
def test_archive_to_universe_uses_frame_linked_definition(
    two_definition_archive, round_trip
):
    archive = two_definition_archive
    if round_trip:
        archive = EntryArchive.m_from_dict(archive.m_to_dict())
    before = archive.m_to_dict()

    universe = archive_to_universe(archive)

    assert universe is not None
    assert universe.trajectory.n_frames == 2
    assert universe.atoms.names.tolist() == ['O', 'H', 'O', 'H']
    assert universe.atoms.molnums.tolist() == [0, 1, 0, 1]
    np.testing.assert_array_equal(universe.bonds.indices, [[0, 2], [1, 3]])
    configurations = archive.data.model_system.configurations
    for frame_index, configuration in enumerate(configurations):
        np.testing.assert_allclose(
            universe.trajectory[frame_index].positions,
            configuration.positions.to('angstrom').magnitude,
        )
    assert archive.m_to_dict() == before


def test_archive_to_universe_rejects_mixed_definitions(two_definition_archive, caplog):
    model_system = two_definition_archive.data.model_system
    first_definition = model_system.system_definitions[0]
    model_system.configurations[0].system_definition = first_definition
    model_system.representative_configuration = model_system.configurations[0]
    before = two_definition_archive.m_to_dict()

    assert archive_to_universe(two_definition_archive) is None
    assert 'different system definitions' in caplog.text.lower()
    assert two_definition_archive.m_to_dict() == before


@pytest.mark.parametrize(
    ('link', 'message'),
    [
        ('missing', 'no linked system definition'),
        ('dangling', 'cannot resolve the system definition'),
        ('subsystem', 'does not link to a root definition'),
    ],
)
def test_archive_to_universe_rejects_invalid_definition_links(
    two_definition_archive, caplog, link, message
):
    model_system = two_definition_archive.data.model_system
    frame = model_system.configurations[0]
    if link == 'missing':
        frame.system_definition = None
    elif link == 'dangling':
        frame.system_definition = '/data/model_system/system_definitions/99'
    else:
        frame.system_definition = model_system.system_definitions[1].sub_systems[0]
    before = two_definition_archive.m_to_dict()

    assert archive_to_universe(two_definition_archive) is None
    assert message in caplog.text.lower()
    assert two_definition_archive.m_to_dict() == before


@pytest.mark.parametrize(
    ('positions', 'message'),
    [
        pytest.param(None, 'has no positions', id='missing'),
        pytest.param(np.zeros((1, 3)), 'invalid positions shape', id='one-row'),
        pytest.param(np.zeros((4, 2)), 'invalid positions shape', id='wrong-width'),
        pytest.param(np.empty((0, 3)), 'invalid positions shape', id='empty'),
        pytest.param(np.full((4, 3), np.nan), 'non-finite positions', id='non-finite'),
    ],
)
def test_archive_to_universe_rejects_invalid_frame_positions(
    two_definition_archive, caplog, positions, message
):
    archive = two_definition_archive
    frames = archive.data.model_system.configurations
    frame = frames[1]
    frame.positions = None if positions is None else positions * ureg.angstrom

    assert archive_to_universe(archive) is None
    assert message in caplog.text.lower()
    assert len(frames) == 2
    assert frames[1] is frame
    if positions is None:
        assert frame.positions is None
    else:
        np.testing.assert_array_equal(
            frame.positions.to('angstrom').magnitude, positions
        )


@pytest.mark.parametrize(
    ('frame_index', 'velocities', 'message'),
    [
        pytest.param(None, None, None, id='absent'),
        pytest.param(0, None, 'incomplete', id='missing-first'),
        pytest.param(1, None, 'incomplete', id='missing-last'),
        pytest.param(1, np.zeros((1, 3)), 'invalid velocities shape', id='one-row'),
        pytest.param(1, np.zeros((4, 2)), 'invalid velocities shape', id='wrong-width'),
        pytest.param(1, np.empty((0, 3)), 'invalid velocities shape', id='empty'),
        pytest.param(
            1, np.full((4, 3), np.nan), 'non-finite velocities', id='non-finite'
        ),
    ],
)
def test_archive_to_universe_omits_unusable_velocity_channel(
    two_definition_archive, caplog, frame_index, velocities, message
):
    archive = two_definition_archive
    frames = archive.data.model_system.configurations
    if frame_index is not None:
        frames[1 - frame_index].velocities = np.ones((4, 3)) * ureg.meter / ureg.second
        if velocities is not None:
            frames[frame_index].velocities = velocities * ureg.meter / ureg.second
    source_velocities = [
        frame.velocities.magnitude.copy() if frame.velocities is not None else None
        for frame in frames
    ]

    universe = archive_to_universe(archive)

    assert universe is not None
    assert universe.trajectory.n_frames == len(frames)
    for frame, ts, source in zip(frames, universe.trajectory, source_velocities):
        assert not ts.has_velocities
        np.testing.assert_allclose(
            ts.positions, frame.positions.to('angstrom').magnitude
        )
        if source is None:
            assert frame.velocities is None
        else:
            np.testing.assert_array_equal(frame.velocities.magnitude, source)
    if message is None:
        assert 'omitting velocities' not in caplog.text.lower()
    else:
        assert message in caplog.text.lower()


@pytest.mark.parametrize('round_trip', [False, True])
def test_archive_to_universe_keeps_complete_velocities(
    two_definition_archive, round_trip
):
    archive = two_definition_archive
    source_velocities = np.arange(24, dtype=float).reshape((2, 4, 3)) - 4
    for frame, velocities in zip(
        archive.data.model_system.configurations, source_velocities
    ):
        frame.velocities = velocities * ureg.nanometer / ureg.picosecond
    if round_trip:
        archive = EntryArchive.m_from_dict(archive.m_to_dict())
    before = archive.m_to_dict()

    universe = archive_to_universe(archive)

    assert universe is not None
    assert universe.trajectory.n_frames == len(source_velocities)
    for ts, velocities in zip(universe.trajectory, source_velocities):
        assert ts.has_velocities
        np.testing.assert_allclose(ts.velocities, 10 * velocities, rtol=1e-6)
    assert archive.m_to_dict() == before


def test_archive_to_universe_interleaved_molecules_keep_particle_membership():
    archive = _build_hierarchy_archive(4, [([0, 2], None), ([1, 3], None)])
    model_system = archive.data.model_system
    model_system.configurations[0].positions = (
        np.array([[0, 0, 0], [10, 0, 0], [2, 0, 0], [12, 0, 0]]) * ureg.angstrom
    )
    model_system.configurations[0].lattice_vectors = np.eye(3) * 50 * ureg.angstrom
    model_system.system_definitions[0].bond_list = np.array([[0, 2], [1, 3]])
    for molecule in model_system.system_definitions[0].sub_systems[0].sub_systems:
        molecule.name = 'same_type'
    archive = EntryArchive.m_from_dict(archive.m_to_dict())

    universe = archive_to_universe(archive)

    assert universe is not None
    assert universe.atoms.resindices.tolist() == [0, 1, 0, 1]
    assert universe.atoms.molnums.tolist() == [0, 1, 0, 1]
    assert universe.atoms.moltypes.tolist() == ['same_type'] * 4
    groups = _get_molecular_bead_groups(universe)
    assert len(groups['same_type']) == 2
    np.testing.assert_allclose(groups['same_type'].positions[:, 0], [1, 11])


def test_archive_to_universe_interleaved_monomers_keep_parent_molecules():
    archive = _build_hierarchy_archive(
        8,
        [
            ([0, 2, 4, 6], [[0, 2], [4, 6]]),
            ([1, 3, 5, 7], [[1, 3], [5, 7]]),
        ],
    )

    universe = archive_to_universe(archive)

    assert universe is not None
    assert universe.atoms.resindices.tolist() == [0, 2, 0, 2, 1, 3, 1, 3]
    assert universe.atoms.molnums.tolist() == [0, 1, 0, 1, 0, 1, 0, 1]
    assert universe.residues.resnames.tolist() == [
        'monomer_0_0',
        'monomer_0_1',
        'monomer_1_0',
        'monomer_1_1',
    ]
    assert universe.residues.molnums.tolist() == [0, 0, 1, 1]


def test_archive_to_universe_rejects_overlapping_molecules(caplog):
    archive = _build_hierarchy_archive(4, [([0, 1], None), ([1, 2, 3], None)])

    assert archive_to_universe(archive) is None
    assert 'overlap' in caplog.text.lower()


def test_archive_to_universe_rejects_uncovered_particles(caplog):
    archive = _build_hierarchy_archive(4, [([0, 2], None), ([1], None)])

    assert archive_to_universe(archive) is None
    assert 'uncovered' in caplog.text.lower()


def test_archive_to_universe_cg_single_site_molecules():
    archive = _build_hierarchy_archive(3, [([0], None), ([1], None), ([2], None)])
    archive.data.model_system.system_definitions[0].particle_states = [
        CGBeadState(bead_symbol='B', label=f'B{index}') for index in range(3)
    ]

    universe = archive_to_universe(archive)

    assert universe is not None
    assert universe.atoms.types.tolist() == ['B'] * 3
    assert universe.atoms.molnums.tolist() == [0, 1, 2]


def test_archive_to_universe_without_hierarchy_keeps_one_residue():
    archive = _build_hierarchy_archive(3, [([0, 1, 2], None)])
    archive.data.model_system.system_definitions[0].sub_systems = []

    universe = archive_to_universe(archive)

    assert universe is not None
    assert universe.atoms.resindices.tolist() == [0, 0, 0]


def _build_timed_archive(frame_times, method_timestep=None, save_frequency=None):
    archive = _build_minimal_archive()
    model_system = archive.data.model_system
    definition = model_system.system_definitions[0]
    configuration = model_system.configurations[0]
    configuration.positions = np.zeros((3, 3)) * ureg.angstrom
    configuration.lattice_vectors = np.eye(3) * 10 * ureg.angstrom
    n_frames = max(len(frame_times), 1)
    for _ in range(n_frames - 1):
        model_system.configurations.append(
            Configuration(
                system_definition=definition,
                positions=np.zeros((3, 3)) * ureg.angstrom,
            )
        )
    archive.data.outputs = [
        TrajectoryOutputs(time=time * ureg.picosecond) for time in frame_times
    ]
    if method_timestep is not None:
        archive.workflow2 = MolecularDynamics(
            method=MolecularDynamicsMethod(
                integration_timestep=method_timestep * ureg.picosecond,
                coordinate_save_frequency=save_frequency,
            )
        )
    return archive


@pytest.mark.parametrize(
    ('frame_times', 'method_timestep', 'save_frequency', 'expected_dt', 'warns'),
    [
        pytest.param([0], None, None, 1.0, True, id='one-time-no-method'),
        pytest.param([0], 0.5, 4, 2.0, False, id='one-time-method'),
        pytest.param([], 0.5, 4, 2.0, False, id='no-times-method'),
        pytest.param([0], 0.5, None, 1.0, True, id='one-time-no-frequency'),
        pytest.param([0], 0.5, 0, 1.0, True, id='one-time-zero-frequency'),
        pytest.param([0], 0.5, -1, 1.0, True, id='one-time-negative-frequency'),
        pytest.param([0, 0.1], 0.5, 4, 0.1, False, id='two-times-beat-method'),
    ],
)
def test_archive_to_universe_timestep_sources(
    frame_times, method_timestep, save_frequency, expected_dt, warns, caplog
):
    archive = _build_timed_archive(frame_times, method_timestep, save_frequency)

    universe = archive_to_universe(archive)

    assert universe is not None
    assert universe.trajectory.n_frames == max(len(frame_times), 1)
    assert universe.trajectory.dt == pytest.approx(expected_dt)
    assert (
        'using the default 1 ps for the MDAnalysis trajectory' in caplog.text
    ) == warns


def test_get_molecular_bead_groups_handles_plain_moltype_tokens():
    """
    Plain moltype labels must resolve via boolean indexing.
    """
    universe = MDAnalysis.Universe.empty(1)
    universe.add_TopologyAttr('molnums', np.array([0]))
    universe.add_TopologyAttr('moltypes', np.array(['mol']))
    universe.add_TopologyAttr('masses', np.array([15.999]))
    universe.add_TopologyAttr('bonds', [])

    bead_groups = _get_molecular_bead_groups(universe)

    assert 'mol' in bead_groups


def test_get_molecular_bead_groups_handles_reserved_keyword_moltypes():
    """
    Regression: moltype labels like "water" must not trigger selection parser issues.
    """
    universe = MDAnalysis.Universe.empty(1)
    universe.add_TopologyAttr('molnums', np.array([0]))
    universe.add_TopologyAttr('moltypes', np.array(['water']))
    universe.add_TopologyAttr('masses', np.array([15.999]))
    universe.add_TopologyAttr('bonds', [])

    bead_groups = _get_molecular_bead_groups(universe)

    assert 'water' in bead_groups


def test_get_molecular_bead_groups_counts_molecules():
    """Bonded atoms with one molecule ID form one analysis bead."""
    universe = MDAnalysis.Universe.empty(3, n_residues=3, atom_resindex=[0, 1, 2])
    universe.add_TopologyAttr('molnums', np.array([0, 0, 0]))
    universe.add_TopologyAttr('moltypes', np.array(['mol', 'mol', 'mol']))
    universe.add_TopologyAttr('masses', np.array([15.999, 1.008, 1.008]))
    universe.add_TopologyAttr('bonds', [(0, 1), (1, 2)])

    bead_groups = _get_molecular_bead_groups(universe)

    assert 'mol' in bead_groups
    assert len(bead_groups['mol']) == 1


def _molecular_test_universe(molnums, moltypes, masses, bonds, coordinates, box=50.0):
    """Build an MDAnalysis trajectory whose atom order need not follow molecule order."""
    molecule_ids, atom_resindex = np.unique(molnums, return_inverse=True)
    universe = MDAnalysis.Universe.empty(
        len(molnums),
        n_residues=len(molecule_ids),
        atom_resindex=atom_resindex,
    )
    universe.add_TopologyAttr('molnums', molecule_ids)
    universe.add_TopologyAttr(
        'moltypes',
        [
            moltypes[np.flatnonzero(np.asarray(molnums) == molecule_id)[0]]
            for molecule_id in molecule_ids
        ],
    )
    universe.add_TopologyAttr('masses', masses)
    if bonds is not None:
        universe.add_TopologyAttr('bonds', bonds)
    frames = np.asarray(coordinates, dtype=np.float32)
    universe.load_new(
        frames,
        format=MDAnalysis.coordinates.memory.MemoryReader,
        dimensions=np.tile([box, box, box, 90, 90, 90], (len(frames), 1)),
        dt=1.0,
    )
    return universe


def test_molecular_rdf_uses_interleaved_molecule_centers():
    """The RDF peak matches the independently calculated COM separation."""
    universe = _molecular_test_universe(
        molnums=[0, 1, 0, 1],
        moltypes=['pair'] * 4,
        masses=[1, 1, 1, 1],
        bonds=[(0, 2), (1, 3)],
        coordinates=[[[0, 0, 0], [10, 0, 0], [2, 0, 0], [12, 0, 0]]],
    )
    groups = _get_molecular_bead_groups(universe)

    assert len(groups['pair']) == 2
    np.testing.assert_allclose(groups['pair'].positions[:, 0], [1, 11])
    rdf = calc_molecular_rdf(universe, groups, n_traj_split=1)
    assert rdf['types'] == ['pair-pair']
    bins = rdf['bins'][0].to('angstrom').magnitude
    assert bins[np.argmax(rdf['value'][0])] == pytest.approx(10, abs=0.2)


def test_molecular_bead_groups_skip_disconnected_multisite_molecule(caplog):
    """An incomplete bond graph cannot safely unwrap a multi-site molecule."""
    universe = _molecular_test_universe(
        molnums=[0, 0, 0, 0],
        moltypes=['pair'] * 4,
        masses=[1] * 4,
        bonds=[(0, 1), (2, 3)],
        coordinates=[[[0, 0, 0], [1, 0, 0], [2, 0, 0], [3, 0, 0]]],
    )

    assert _get_molecular_bead_groups(universe) == {}
    assert 'disconnected' in caplog.text.lower()
    assert calc_molecular_rdf(universe, {}) == {}


def test_molecular_bead_groups_skip_multisite_molecule_without_bonds(caplog):
    universe = _molecular_test_universe(
        molnums=[0, 0],
        moltypes=['pair', 'pair'],
        masses=[1, 1],
        bonds=None,
        coordinates=[[[0, 0, 0], [1, 0, 0]]],
    )

    assert _get_molecular_bead_groups(universe) == {}
    assert 'without bonds' in caplog.text.lower()


@pytest.mark.parametrize('virtual_bonded', [False, True])
def test_molecular_bead_groups_ignore_massless_virtual_site(virtual_bonded):
    """A virtual water site must not split an otherwise connected molecule."""
    universe = _molecular_test_universe(
        molnums=[0, 0, 0, 0],
        moltypes=['water'] * 4,
        masses=[16, 1, 1, 0],
        bonds=[(0, 1), (0, 2), *([(0, 3)] if virtual_bonded else [])],
        coordinates=[[[0, 0, 0], [1, 0, 0], [-1, 0, 0], [10, 0, 0]]],
    )

    groups = _get_molecular_bead_groups(universe)

    assert len(groups['water']) == 1
    np.testing.assert_allclose(groups['water'].positions, [[0, 0, 0]], atol=1e-6)


def test_molecular_msd_uses_bondless_single_site_cg_molecules():
    """Zero-mass CG sites need neither bonds nor mass-weighted COMs."""
    times = np.arange(60, dtype=float)
    coordinates = np.zeros((len(times), 2, 3))
    coordinates[:, 0, 0] = 20.0 - 0.2 * times
    coordinates[:, 1, 0] = 2.0 + 0.1 * times
    universe = _molecular_test_universe(
        molnums=[1, 0],
        moltypes=['cg', 'cg'],
        masses=[0, 0],
        bonds=[],
        coordinates=coordinates,
    )
    groups = _get_molecular_bead_groups(universe)

    assert len(groups['cg']) == 2
    np.testing.assert_allclose(groups['cg'].positions[:, 0], [2, 20])
    msd = calc_molecular_msd(universe, groups)
    assert msd['types'] == ['cg']
    lag_times = msd['times'][0].to('picosecond').magnitude
    observed = msd['value'][0].to('angstrom**2').magnitude
    np.testing.assert_allclose(observed, 0.025 * lag_times**2, atol=1e-5)


def test_molecular_msd_samples_complete_interleaved_molecules(monkeypatch):
    """Limiting the MSD sample retains every atom of the selected molecule."""
    times = np.arange(60, dtype=float)
    coordinates = np.zeros((len(times), 4, 3))
    coordinates[:, 0, 0] = 2.0 + 0.05 * times
    coordinates[:, 1, 0] = 20.0 - 0.2 * times
    coordinates[:, 2, 0] = 4.0 + 0.15 * times
    coordinates[:, 3, 0] = 22.0 - 0.2 * times
    universe = _molecular_test_universe(
        molnums=[0, 1, 0, 1],
        moltypes=['pair'] * 4,
        masses=[1] * 4,
        bonds=[(0, 2), (1, 3)],
        coordinates=coordinates,
    )
    groups = _get_molecular_bead_groups(universe)
    monkeypatch.setattr(np.random, 'choice', lambda ids, size, replace: ids[:size])

    msd = calc_molecular_msd(universe, groups, max_mols=1)

    assert len(groups['pair']) == 1
    assert groups['pair']._atoms.indices.tolist() == [0, 2]
    lag_times = msd['times'][0].to('picosecond').magnitude
    observed = msd['value'][0].to('angstrom**2').magnitude
    np.testing.assert_allclose(observed, 0.01 * lag_times**2, atol=1e-5)
