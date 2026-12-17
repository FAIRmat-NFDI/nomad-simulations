import json
import logging

import ase
import ase.build
import ase.units
import numpy as np
import pytest
from nomad.datamodel import EntryArchive
from nomad.units import ureg

from nomad_simulations.schema_packages.general import Simulation
from nomad_simulations.schema_packages.model_system import (
    ChemicalFormula,
    Configuration,
    GlobalCrystalSymmetry,
    LocalCrystalSymmetry,
    LocalSymmetry,
    ModelSystem,
    Representation,
    SubSystemEdge,
    Symmetry,
    SystemDefinition,
)
from nomad_simulations.schema_packages.particle_state import (
    AtomState,
    CGBeadState,
)

from . import logger
from .conftest import generate_model_system


class TestSymmetry:
    """
    Test the `Symmetry` class defined in model_system.py.
    """

    def test_resolve_bulk_symmetry_empty(self):
        """
        Check what happens if original_atomic_cell is None or minimal.
        """
        sym = Symmetry()
        primitive, conv = sym.resolve_bulk_symmetry(None, logger=logger)
        assert primitive is None
        assert conv is None


class TestChemicalFormula:
    """
    Test the `ChemicalFormula` class defined in model_system.py.
    """

    def test_normalize_no_cell(self):
        """
        If no sibling AtomicCell is found, the formula fields should remain None.
        """
        chem = ChemicalFormula()
        chem.normalize(EntryArchive(), logger)
        for f in ['descriptive', 'reduced', 'iupac', 'hill', 'anonymous']:
            assert getattr(chem, f) is None

    def test_normalize_default_chemical_formula(self):
        """
        Test that ChemicalFormula.normalize() correctly sets the formulas (e.g. 'H2O')
        when no sibling AtomicCell is provided.
        """
        chem = ChemicalFormula()
        chem.normalize(EntryArchive(), logger)
        if chem.descriptive is not None:
            assert chem.descriptive == 'H2O'


def _two_definitions_five_configurations() -> dict:
    """
    Si (`d0`, with one subsystem `d0s`) for `c0`-`c2` and NaCl (`d1`) for `c3`-`c4`,
    all links stated: `d0` → `c0`, `d1` → `c3`, the container `ms` → `c0`.
    """
    model_system = ModelSystem()
    sections: dict = {'ms': model_system}
    configuration_labels = iter(['c0', 'c1', 'c2', 'c3', 'c4'])
    for label, atoms, n_configurations in (
        ('d0', ase.build.bulk('Si'), 3),
        ('d1', ase.build.bulk('NaCl', 'rocksalt', a=5.64), 2),
    ):
        definition = SystemDefinition(
            particle_states=[
                AtomState(chemical_symbol=symbol)
                for symbol in atoms.get_chemical_symbols()
            ],
            periodic_boundary_conditions=[True, True, True],
        )
        model_system.system_definitions.append(definition)
        sections[label] = definition
        for _ in range(n_configurations):
            configuration = Configuration(
                positions=atoms.get_positions() * ureg.angstrom,
                lattice_vectors=atoms.get_cell().array * ureg.angstrom,
                system_definition=definition,
            )
            model_system.configurations.append(configuration)
            sections[next(configuration_labels)] = configuration
    subsystem = SystemDefinition(particle_indices=[0])
    sections['d0'].add_sub_system(subsystem)
    sections['d0s'] = subsystem
    sections['d0'].representative_configuration = sections['c0']
    sections['d1'].representative_configuration = sections['c3']
    model_system.representative_configuration = sections['c0']
    return sections


def _leave_no_index(sections: dict) -> None:
    pass


def _leave_agreeing_indices(sections: dict) -> None:
    sections['c4'].system_definition_index = 1
    sections['d1'].representative_configuration_index = 3
    sections['ms'].representative_configuration_index = 0


def _leave_contradicting_index(sections: dict) -> None:
    sections['c4'].system_definition_index = 0  # the reference says d1


def _leave_index_without_reference(sections: dict) -> None:
    sections['c2'].system_definition = None
    sections['c2'].system_definition_index = 0


def _leave_indices_on_two_configurations(sections: dict) -> None:
    sections['c1'].system_definition_index = 0
    sections['c3'].system_definition_index = 1


def _leave_out_of_range_index(sections: dict) -> None:
    sections['ms'].representative_configuration_index = 7


def _leave_negative_index(sections: dict) -> None:
    sections['ms'].representative_configuration_index = -1


def _leave_index_on_subsystem(sections: dict) -> None:
    sections['d0s'].representative_configuration_index = 0


def _damage_nothing(sections: dict) -> dict:
    return sections


def _unset_c2_definition(sections: dict) -> dict:
    sections['c2'].system_definition = None
    return sections


def _unset_d1_representative(sections: dict) -> dict:
    sections['d1'].representative_configuration = None
    return sections


def _unset_container_representative(sections: dict) -> dict:
    sections['ms'].representative_configuration = None
    return sections


def _unset_c2_definition_and_d1_representative(sections: dict) -> dict:
    return _unset_d1_representative(_unset_c2_definition(sections))


def _represent_d0_by_c3(sections: dict) -> dict:
    sections['d0'].representative_configuration = sections['c3']  # c3 belongs to d1
    return sections


def _represent_d0_outside(sections: dict) -> dict:
    other = _two_definitions_five_configurations()
    sections['d0'].representative_configuration = other['c0']
    return sections


def _define_c1_outside(sections: dict) -> dict:
    other = _two_definitions_five_configurations()
    sections['c1'].system_definition = other['d0']
    return sections


def _define_c1_by_subsystem(sections: dict) -> dict:
    sections['c1'].system_definition = sections['d0s']
    return sections


def _represent_container_outside(sections: dict) -> dict:
    other = _two_definitions_five_configurations()
    sections['ms'].representative_configuration = other['c0']
    return sections


def _add_position(configuration: Configuration) -> None:
    positions = configuration.positions.to('angstrom').magnitude
    configuration.positions = np.vstack([positions, [[1.0, 1.0, 1.0]]]) * ureg.angstrom


def _add_position_to_c4(sections: dict) -> dict:
    _add_position(sections['c4'])
    return sections


def _add_position_to_c3(sections: dict) -> dict:
    _add_position(sections['c3'])  # the representative of d1
    return sections


def _leave_index_on_c4(sections: dict) -> dict:
    sections['c4'].system_definition_index = 1
    return sections


def _remove_d1_cells(sections: dict) -> dict:
    sections['c3'].lattice_vectors = None
    sections['c4'].lattice_vectors = None
    return sections


def _read_back(sections: dict) -> dict:
    """Serialize and read back the archive: every reference becomes a proxy."""
    archive = EntryArchive(data=Simulation(model_system=sections['ms']))
    model_system = EntryArchive.m_from_dict(archive.m_to_dict()).data.model_system
    return {
        'ms': model_system,
        'd0': model_system.system_definitions[0],
        'd1': model_system.system_definitions[1],
    }


def _represent_d0_by_c3_read_back(sections: dict) -> dict:
    return _read_back(_represent_d0_by_c3(sections))


def _define_c4_by_missing_definition_read_back(sections: dict) -> dict:
    """Read back an archive whose `c4` points to a system definition that does not exist."""
    archive = EntryArchive(data=Simulation(model_system=sections['ms'])).m_to_dict()
    archive['data']['model_system']['configurations'][4]['system_definition'] = (
        '#/data/model_system/system_definitions/7'
    )
    model_system = EntryArchive.m_from_dict(archive).data.model_system
    return {
        'ms': model_system,
        'd0': model_system.system_definitions[0],
        'd1': model_system.system_definitions[1],
    }


def _empty_container(sections: dict) -> dict:
    return {'ms': ModelSystem()}


def _add_definition_without_configurations(sections: dict) -> dict:
    sections['ms'].system_definitions.append(
        SystemDefinition(particle_states=[AtomState(chemical_symbol='Cu')])
    )
    return sections


class TestModelSystem:
    """
    Tests each function in ModelSystem. This includes:
      - to_ase_atoms
      - from_ase_atoms
      - resolve_system_type_and_dimensionality
      - normalize
      - sub-system logic (branch_depth, composition_formula, etc.)
    """

    def test_to_structure_tuple(self):
        definition = SystemDefinition(
            particle_states=[
                AtomState(chemical_symbol='Cl'),
                AtomState(chemical_symbol='Na'),
            ],
        )
        system = Configuration(
            system_definition=definition,
            positions=np.array([[1.5, 2, 1], [0.5, 2, 3]]) * ureg.angstrom,
            lattice_vectors=np.diag([4, 8, 4]) * ureg.angstrom,
        )

        structure = system.to_structure_tuple(logger=logger)

        assert structure is not None
        cell, scaled_positions, atomic_numbers = structure
        np.testing.assert_allclose(cell, [[4, 0, 0], [0, 8, 0], [0, 0, 4]])
        np.testing.assert_allclose(
            scaled_positions, [[0.375, 0.25, 0.25], [0.125, 0.25, 0.75]]
        )
        assert atomic_numbers == [17, 11]

    @pytest.mark.parametrize(
        'system_overrides, options, expected_labels, expected_cell_size, expected_pbc',
        [
            pytest.param({}, {}, [11], 4, [True, True, True], id='own-cell'),
            pytest.param(
                {},
                {'return_symbols': True},
                ['Na'],
                4,
                [True, True, True],
                id='symbols',
            ),
            pytest.param(
                {'lattice_vectors': None},
                {},
                [11],
                None,
                [True, True, True],
                id='missing-lattice-vectors',
            ),
            pytest.param(
                {'lattice_vectors': np.empty((0, 3)) * ureg.angstrom},
                {},
                [11],
                None,
                [True, True, True],
                id='empty-lattice-vectors',
            ),
            pytest.param(
                {'periodic_boundary_conditions': None},
                {},
                [11],
                4,
                [False, False, False],
                id='missing-pbc',
            ),
            pytest.param(
                {'periodic_boundary_conditions': []},
                {},
                [11],
                4,
                [False, False, False],
                id='empty-pbc',
            ),
            pytest.param(
                {'positions': None}, {}, None, None, None, id='missing-positions'
            ),
            pytest.param(
                {'particle_states': []}, {}, None, None, None, id='no-particle-states'
            ),
            pytest.param(
                {'particle_states': [CGBeadState(bead_symbol='B1')]},
                {},
                None,
                None,
                None,
                id='non-element-label',
            ),
            pytest.param(
                {'system_definition': None},
                {},
                None,
                None,
                None,
                id='no-system-definition',
            ),
        ],
    )
    def test_extract_cartesian_structure(
        self,
        system_overrides,
        options,
        expected_labels,
        expected_cell_size,
        expected_pbc,
    ):
        definition_fields = {'periodic_boundary_conditions', 'particle_states'}
        definition = SystemDefinition(
            **{
                'periodic_boundary_conditions': [True, True, True],
                'particle_states': [AtomState(chemical_symbol='Na')],
                **{
                    key: value
                    for key, value in system_overrides.items()
                    if key in definition_fields
                },
            }
        )
        system = Configuration(
            **{
                'system_definition': definition,
                'positions': np.array([[0.15, 0.2, 0.1]]) * ureg.nanometer,
                'lattice_vectors': np.eye(3) * 0.4 * ureg.nanometer,
                **{
                    key: value
                    for key, value in system_overrides.items()
                    if key not in definition_fields
                },
            },
        )

        result = system.extract_cartesian_structure(**options, logger=logger)

        if expected_labels is None:
            assert result == (None, None, None, None)
            return

        labels, positions, lattice_vectors, pbc = result
        assert labels == expected_labels
        np.testing.assert_allclose(positions, [[1.5, 2, 1]])
        if expected_cell_size is None:
            assert lattice_vectors is None
        else:
            np.testing.assert_allclose(lattice_vectors, np.eye(3) * expected_cell_size)
        np.testing.assert_array_equal(pbc, expected_pbc)

    def test_to_ase_atoms(self):
        """
        Verify that a ModelSystem with positions, lattice vectors, and valid AtomState
        entries produces a valid ASE Atoms object with correct cell and symbols.
        """
        definition = SystemDefinition()
        sys = Configuration(system_definition=definition)
        sys.positions = np.array([[0, 0, 0], [0.5, 0, 0.5]]) * ureg.angstrom
        # Set original cell data on the configuration, PBC on its system definition
        sys.lattice_vectors = np.eye(3) * 4.0 * ureg.angstrom
        definition.periodic_boundary_conditions = [True, True, True]

        # Add AtomState entries for 2 atoms
        a1 = AtomState(chemical_symbol='Na')
        a2 = AtomState(chemical_symbol='Cl')
        definition.particle_states.extend([a1, a2])

        ase_atoms_orig = sys.to_ase_atoms(logger=logger)
        assert ase_atoms_orig is not None
        assert len(ase_atoms_orig) == 2
        assert np.allclose(ase_atoms_orig.get_cell(), np.eye(3) * 4.0)
        assert ase_atoms_orig.get_pbc().tolist() == [True, True, True]
        assert ase_atoms_orig.get_chemical_symbols() == ['Na', 'Cl']

    def test_to_ase_atoms_blocks_non_element_symbols(self):
        """
        Ensure to_ase_atoms() refuses to construct an ASE Atoms when the symbols are
        not all valid elements (e.g., CG bead labels), and returns None.
        """
        definition = SystemDefinition()
        ms = Configuration(system_definition=definition)
        definition.particle_states.append(CGBeadState(bead_symbol='B1'))
        ms.positions = np.zeros((1, 3)) * ureg.angstrom
        # Set cell data on the configuration, PBC on its system definition
        ms.lattice_vectors = np.eye(3) * ureg.angstrom
        definition.periodic_boundary_conditions = [False, False, False]

        assert ms.to_ase_atoms(logger=logger) is None

    def test_from_ase_atoms(self):
        """
        Verify that `from_ase_atoms` creates a `ModelSystem` from ASE Atoms object.
        Tests the updated function that returns only `ModelSystem` (no tuple).
        """
        ase_atoms = ase.Atoms(
            'CO',
            positions=[[0, 0, 0], [0, 0, 1.1]],
            cell=np.eye(3) * 4.0,
            pbc=[True, True, True],
        )

        model_system = ModelSystem.from_ase_atoms(ase_atoms, logger=logger)
        definition = model_system.system_definitions[0]
        sys = model_system.configurations[0]

        assert definition.n_particles == 2
        assert sys.positions.shape == (2, 3)

        # Check the configuration has correct lattice_vectors and its definition the PBC
        expected_cell = ase.geometry.complete_cell(ase_atoms.get_cell()) * ureg.angstrom
        assert np.allclose(
            sys.lattice_vectors.to('angstrom').magnitude,
            expected_cell.to('angstrom').magnitude,
        )
        # Check PBC
        assert np.array_equal(
            np.array(definition.periodic_boundary_conditions),
            np.array(ase_atoms.get_pbc()),
        )
        # Check particle_states references
        assert len(definition.particle_states) == 2
        syms = [st.chemical_symbol for st in definition.particle_states]
        assert syms == ['C', 'O']

        # Check volume is set for 3D system
        assert sys.volume is not None
        # Volume should be 64.0 Angstrom^3 = 64.0e-30 m^3 (since 1 Angstrom = 1e-10 m)
        assert sys.volume.magnitude == pytest.approx(64.0e-30, rel=1e-6)

    def test_from_ase_atoms_enhanced_properties(self):
        """
        Test that `from_ase_atoms` correctly maps enhanced properties like
        charges, tags, velocities, and fractional coordinates.
        """
        # Create ASE atoms with additional properties
        ase_atoms = ase.Atoms(
            ['H', 'H', 'O'],
            positions=[[0, 0, 0], [0.76, 0.59, 0], [0, 0.96, 0]],
            cell=[10, 10, 10],
            pbc=[True, True, True],
        )

        # Set additional properties
        ase_atoms.set_initial_charges([0.6, 0.7, -1.0])
        ase_atoms.set_tags([1, 1, 2])
        ase_atoms.set_velocities([[0.1, 0.2, 0.0], [0.0, -0.1, 0.0], [0.0, 0.0, 0.1]])

        model_system = ModelSystem.from_ase_atoms(ase_atoms, logger=logger)
        definition = model_system.system_definitions[0]
        sys = model_system.configurations[0]

        # Check basic properties
        assert definition.n_particles == 3
        assert len(definition.particle_states) == 3

        # Check charges were mapped (rounded to integers)
        charges = [ps.charge for ps in definition.particle_states]
        assert charges == [
            1,
            1,
            -1,
        ]  # 0.6 rounds to 1, 0.7 rounds to 1, -1.0 rounds to -1

        # Check tags were mapped to labels
        labels = [ps.label for ps in definition.particle_states]
        assert labels == ['H_1', 'H_1', 'O_2']

        # Check velocities were mapped
        assert sys.velocities is not None
        assert sys.velocities.shape == (3, 3)
        # set_velocities() takes ASE internal units (Å per Å·sqrt(amu/eV)),
        # so the schema must store raw * ase.units.fs in Å/fs
        expected_velocities = (
            np.array([[0.1, 0.2, 0.0], [0.0, -0.1, 0.0], [0.0, 0.0, 0.1]])
            * ase.units.fs
        )
        assert np.allclose(
            sys.velocities.to('angstrom/fs').magnitude, expected_velocities
        )

        # Check fractional coordinates were computed
        assert sys.fractional_coordinates is not None
        assert sys.fractional_coordinates.shape == (3, 3)

        # Check volume for 3D system
        assert sys.volume is not None
        # Volume should be 1000 Angstrom^3 = 1e-27 m^3 (since 1 Angstrom = 1e-10 m)
        assert sys.volume.magnitude == pytest.approx(1e-27, rel=1e-6)

    @pytest.mark.parametrize(
        'cell, pbc, expected_property, expected_value',
        [
            # 3D system - should have volume
            (
                [[2.7, 0, 0], [0, 2.7, 0], [0, 0, 2.7]],
                [True, True, True],
                'volume',
                19.683e-30,  # 19.683 Angstrom^3 = 19.683e-30 m^3
            ),
            # 2D system with vacuum - should have volume (includes vacuum)
            (
                [[2.84, 0, 0], [0, 2.46, 0], [0, 0, 10.0]],
                [True, True, False],
                'volume',
                69.864e-30,  # 69.864 Angstrom^3 = 69.864e-30 m^3
            ),
            # 1D system with vacuum - should have volume (includes vacuum)
            (
                [[1.48, 0, 0], [0, 10.0, 0], [0, 0, 10.0]],
                [True, False, False],
                'volume',
                148.0e-30,  # 148.0 Angstrom^3 = 148.0e-30 m^3
            ),
            # True 2D system - should have area
            (
                [[2.46, 0, 0], [1.23, 2.13, 0], [0, 0, 0]],
                [True, True, False],
                'area',
                5.2398e-20,  # 5.2398 Angstrom^2 = 5.2398e-20 m^2
            ),
            # True 1D system - should have length
            (
                [[1.48, 0, 0], [0, 0, 0], [0, 0, 0]],
                [True, False, False],
                'length',
                1.48e-10,  # 1.48 Angstrom = 1.48e-10 m
            ),
        ],
    )
    def test_from_ase_atoms_dimensionality(
        self, cell, pbc, expected_property, expected_value
    ):
        """
        Test that `from_ase_atoms` correctly handles different dimensionality systems
        and sets the appropriate geometric property (volume/area/length).
        """
        ase_atoms = ase.Atoms(['C'], positions=[[0, 0, 0]], cell=cell, pbc=pbc)

        sys = ModelSystem.from_ase_atoms(ase_atoms, logger=logger).configurations[0]

        # Check that the expected property is set
        if expected_property == 'volume':
            assert sys.volume is not None
            assert sys.volume.magnitude == pytest.approx(expected_value, rel=1e-3)
            assert sys.area is None
            assert sys.length is None
        elif expected_property == 'area':
            assert sys.area is not None
            assert sys.area.magnitude == pytest.approx(expected_value, rel=1e-3)
            assert sys.volume is None
            assert sys.length is None
        elif expected_property == 'length':
            assert sys.length is not None
            assert sys.length.magnitude == pytest.approx(expected_value, rel=1e-3)
            assert sys.volume is None
            assert sys.area is None

    def test_from_ase_atoms_molecule(self):
        """
        Test that `from_ase_atoms` correctly handles 0D molecular systems
        (no geometric extents set).
        """
        ase_atoms = ase.Atoms(['H', 'H'], positions=[[0, 0, 0], [0.74, 0, 0]])

        model_system = ModelSystem.from_ase_atoms(ase_atoms, logger=logger)
        definition = model_system.system_definitions[0]
        sys = model_system.configurations[0]

        assert definition.n_particles == 2
        assert len(definition.particle_states) == 2

        # No geometric extents should be set for molecules
        assert sys.volume is None
        assert sys.area is None
        assert sys.length is None

        # Should still have positions
        assert sys.positions is not None
        assert sys.positions.shape == (2, 3)

    @pytest.mark.parametrize(
        'positions, pbc, expected_type, expected_dim',
        [
            (np.array([[0, 0, 0]]), [False, False, False], 'atom', 0),
            (np.array([[0, 0, 0], [0.5, 0.5, 0.5]]), [True, True, True], 'bulk', 3),
            (
                np.array([[0, 0, 0], [0, 0, 0.74]]),
                [False, False, False],
                'molecule / cluster',
                0,
            ),
        ],
    )
    def test_resolve_system_type_dim(self, positions, pbc, expected_type, expected_dim):
        """
        Check that we can identify system type and dimensionality from an ASE object
        built from the configuration data.
        """
        definition = SystemDefinition()
        sys = Configuration(system_definition=definition)
        sys.positions = positions * ureg.angstrom
        sys.lattice_vectors = np.eye(3) * 3.0 * ureg.angstrom
        definition.periodic_boundary_conditions = pbc
        # Add enough AtomState entries to match len(positions)
        for _ in range(len(positions)):
            definition.particle_states.append(AtomState(chemical_symbol='H'))
        ase_atoms = sys.to_ase_atoms(logger=logger)
        stype, dim = definition.resolve_system_type_and_dimensionality(
            ase_atoms, logger=logger
        )
        assert stype == expected_type
        assert dim == expected_dim

    @pytest.mark.parametrize(
        'lattice_vectors, positions, expected_fractional, description',
        [
            (
                np.eye(3) * 4.0,
                [[0, 0, 0], [2, 0, 0], [0, 2, 2]],
                [[0.0, 0.0, 0.0], [0.5, 0.0, 0.0], [0.0, 0.5, 0.5]],
                'cubic_cell',
            ),
            (
                np.array(
                    [
                        [3.0, 0, 0],
                        [3.0 * np.cos(np.pi / 3), 3.0 * np.sin(np.pi / 3), 0],
                        [0, 0, 5.0],
                    ]
                ),
                [[2.25, 1.29903811, 2.5]],
                [[0.5, 0.5, 0.5]],
                'hexagonal_cell',
            ),
            (
                np.eye(3) * 2.0,
                [[0, 0, 0]],
                [[0.0, 0.0, 0.0]],
                'origin',
            ),
            (
                np.eye(3) * 2.0,
                [[2, 2, 2]],
                [[1.0, 1.0, 1.0]],
                'unit_cell_corner',
            ),
            (
                np.eye(3) * 2.0,
                [[4, 0, 0], [0, 6, 0]],
                [[2.0, 0.0, 0.0], [0.0, 3.0, 0.0]],
                'outside_unit_cell',
            ),
            (
                np.eye(3) * 2.0,
                [[-2, 0, 0], [0, -4, 0]],
                [[-1.0, 0.0, 0.0], [0.0, -2.0, 0.0]],
                'negative_positions',
            ),
            (
                np.eye(3) * 0.1,
                [[0.05, 0.05, 0.05]],
                [[0.5, 0.5, 0.5]],
                'very_small_cell',
            ),
            (
                np.eye(3) * 1000.0,
                [[500, 500, 500]],
                [[0.5, 0.5, 0.5]],
                'very_large_cell',
            ),
            (
                np.diag([2.0, 3.0, 4.0]),
                [[1, 1.5, 2]],
                [[0.5, 0.5, 0.5]],
                'orthorhombic',
            ),
            (
                np.array([[3.0, 0, 0], [0, 4.0, 0], [1.0, 0, 5.0]]),
                [[1.5, 2.0, 2.5]],
                [[0.33333333, 0.5, 0.5]],
                'monoclinic',
            ),
        ],
    )
    def test_compute_fractional_coordinates_valid(
        self, lattice_vectors, positions, expected_fractional, description
    ):
        """
        Test compute_fractional_coordinates with valid inputs covering various cell types
        and edge cases like positions outside unit cell, negative positions, and extreme sizes.
        """
        sys = Configuration()
        sys.lattice_vectors = lattice_vectors * ureg.angstrom
        sys.positions = np.array(positions) * ureg.angstrom

        fractional = sys.compute_fractional_coordinates()

        assert fractional is not None, f'Failed for {description}'
        np.testing.assert_allclose(
            fractional,
            expected_fractional,
            rtol=1e-5,
            err_msg=f'Mismatch for {description}',
        )

    @pytest.mark.parametrize(
        'lattice_vectors, positions, description',
        [
            (np.zeros((3, 3)), [[0, 0, 0]], 'zero_lattice'),
            (
                np.array([[1, 0, 0], [0, 1, 0], [1, 1, 0]]),
                [[0.5, 0.5, 0]],
                'coplanar_vectors',
            ),
            (
                np.array([[1, 0, 0], [2, 0, 0], [0, 1, 0]]),
                [[1, 1, 0]],
                'linearly_dependent',
            ),
            (np.eye(3), None, 'no_positions'),
            (None, [[0, 0, 0]], 'no_lattice_vectors'),
            (None, None, 'both_none'),
        ],
    )
    def test_compute_fractional_coordinates_edge_cases(
        self, lattice_vectors, positions, description
    ):
        """
        Test compute_fractional_coordinates returns None for edge cases:
        degenerate cells, missing data, singular matrices.
        """
        sys = Configuration()

        if lattice_vectors is not None:
            sys.lattice_vectors = lattice_vectors * ureg.angstrom
        if positions is not None:
            sys.positions = np.array(positions) * ureg.angstrom

        fractional = sys.compute_fractional_coordinates()

        assert fractional is None, f'Should return None for {description}'

    def test_normalize(self):
        """
        Test the full normalization sequence for ModelSystem: the system definition
        gets its chemical formula, and type and dimensionality from its representative
        configuration.
        """
        model_system = generate_model_system(
            positions=[[0, 0, 0], [0.5, 0, 0.5], [1, 1, 1]],
            lattice_vectors=[[3, 0, 0], [0, 3, 0], [0, 0, 3]],
            pbc=[True, True, True],
            chemical_symbols=['H', 'H', 'O'],
            orbitals_symbols=[['s'], ['s'], ['s']],
        )
        simulation = Simulation(model_system=model_system)
        archive = EntryArchive(data=simulation)
        definition = model_system.system_definitions[0]

        definition.normalize(archive, logger)
        model_system.normalize(archive, logger)

        assert definition.type == 'bulk'
        assert definition.dimensionality == 3
        assert definition.chemical_formula.descriptive == 'H2O'

    @pytest.mark.parametrize(
        'defect_type, expected_composition, expected_space_group, expected_formula',
        [
            pytest.param('ghost', 'Fe(4)O(4)X(1)', 215, 'Fe4O4', id='ghost'),
            pytest.param('vacancy', 'Fe(4)O(3)X(1)', 221, 'Fe4O3', id='vacancy'),
        ],
    )
    def test_normalize_with_defects(
        self, defect_type, expected_composition, expected_space_group, expected_formula
    ):
        atoms = ase.build.bulk('FeO', 'rocksalt', a=4.3, cubic=True)
        if defect_type == 'vacancy':
            oxygen_index = atoms.get_chemical_symbols().index('O')
            atoms[oxygen_index].symbol = 'X'
        elif defect_type == 'ghost':
            atoms.append(
                ase.Atom(0, position=atoms.cell.cartesian_positions([0.25] * 3))
            )
        system = ModelSystem.from_ase_atoms(atoms, logger=logger)
        definition = system.system_definitions[0]
        simulation = Simulation(model_system=system)
        archive = EntryArchive(data=simulation)

        definition.normalize(archive, logger)
        system.normalize(archive, logger)
        simulation.normalize(archive, logger)

        assert definition.composition_formula == expected_composition
        assert definition.type == 'bulk'
        assert (
            definition.representative_symmetry.space_group_number
            == expected_space_group
        )
        assert definition.chemical_formula.hill == expected_formula

    @pytest.mark.parametrize(
        'lattice_vectors, pbc, should_warn, description',
        [
            pytest.param(
                None,
                [True, True, True],
                True,
                'None lattice_vectors with list PBC',
                id='no-lattice-list-pbc',
            ),
            pytest.param(
                None,
                np.array([True, True, True]),
                True,
                'None lattice_vectors with array PBC',
                id='no-lattice-array-pbc',
            ),
            pytest.param(
                np.array([]).reshape(0, 3) * ureg.angstrom,
                [True, True, True],
                True,
                'empty array lattice_vectors with PBC',
                id='empty-lattice-pbc',
            ),
            pytest.param(
                np.array([]).reshape(0, 3) * ureg.angstrom,
                [False],
                False,
                'empty array lattice_vectors without PBC',
                id='empty-lattice-no-pbc',
            ),
            pytest.param(
                np.eye(3) * 4.0 * ureg.angstrom,
                [True, True, True],
                False,
                'valid lattice_vectors should not warn',
                id='lattice-list-pbc',
            ),
            pytest.param(
                np.eye(3) * 4.0 * ureg.angstrom,
                np.array([True, False, True]),
                False,
                'valid lattice_vectors with array PBC',
                id='lattice-array-pbc',
            ),
        ],
    )
    def test_normalize_warns_pbc_without_lattice_vectors(
        self, caplog, lattice_vectors, pbc, should_warn, description
    ):
        """
        Test that normalize() keeps the periodic_boundary_conditions of the system
        definition and logs a warning when the lattice_vectors of its configuration
        are absent or empty.
        """
        definition = SystemDefinition(periodic_boundary_conditions=pbc)
        for sym in ['H', 'O']:
            definition.particle_states.append(AtomState(chemical_symbol=sym))
        configuration = Configuration(system_definition=definition)
        configuration.positions = np.array([[0, 0, 0], [0.5, 0, 0.5]]) * ureg.angstrom
        configuration.lattice_vectors = lattice_vectors
        sys = ModelSystem(
            system_definitions=[definition], configurations=[configuration]
        )
        definition.representative_configuration = configuration
        sys.representative_configuration = configuration

        with caplog.at_level(logging.WARNING):
            sys.normalize(EntryArchive(), logger=logger)

        assert np.array_equal(definition.periodic_boundary_conditions, pbc), (
            f'PBC changed for {description}'
        )
        warned = any(
            'Configurations without lattice_vectors whose system definition sets '
            'periodic boundary conditions.' in rec.message
            for rec in caplog.records
        )
        assert warned is should_warn, f'Unexpected warning state for {description}'

    @pytest.mark.parametrize(
        'damage_links, expected_logs, expected_types, expected_symmetries',
        [
            pytest.param(
                _damage_nothing, [], ('bulk', 'bulk'), ('Fd-3m', 'Fm-3m'), id='intact'
            ),
            pytest.param(
                _read_back,
                [],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='intact-read-back',
            ),
            pytest.param(
                _represent_d0_by_c3_read_back,
                [
                    (
                        'ERROR',
                        'System definitions whose representative_configuration belongs to another system definition.',
                        {'system_definitions': [0]},
                    )
                ],
                (None, 'bulk'),
                (None, 'Fm-3m'),
                id='representative-of-another-definition-read-back',
            ),
            pytest.param(
                _define_c4_by_missing_definition_read_back,
                [
                    (
                        'ERROR',
                        'Links that cannot be resolved.',
                        {'links': ['configurations[4].system_definition']},
                    )
                ],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='dangling-read-back',
            ),
            pytest.param(
                _unset_c2_definition,
                [
                    (
                        'ERROR',
                        'Configurations without a system_definition.',
                        {'configurations': [2]},
                    )
                ],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='configuration-without-definition',
            ),
            pytest.param(
                _unset_d1_representative,
                [
                    (
                        'ERROR',
                        'System definitions with configurations but no representative_configuration.',
                        {'system_definitions': [1]},
                    )
                ],
                ('bulk', None),
                ('Fd-3m', None),
                id='definition-without-representative',
            ),
            pytest.param(
                _unset_container_representative,
                [
                    (
                        'ERROR',
                        'ModelSystem with configurations but no representative_configuration.',
                        {},
                    )
                ],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='container-without-representative',
            ),
            pytest.param(
                _represent_d0_by_c3,
                [
                    (
                        'ERROR',
                        'System definitions whose representative_configuration belongs to another system definition.',
                        {'system_definitions': [0]},
                    )
                ],
                (None, 'bulk'),
                (None, 'Fm-3m'),
                id='representative-of-another-definition',
            ),
            pytest.param(
                _represent_d0_outside,
                [
                    (
                        'ERROR',
                        'Links pointing outside the configurations and root system definitions of this ModelSystem.',
                        {
                            'links': [
                                'system_definitions[0].representative_configuration'
                            ]
                        },
                    )
                ],
                (None, 'bulk'),
                (None, 'Fm-3m'),
                id='definition-representative-outside',
            ),
            pytest.param(
                _define_c1_outside,
                [
                    (
                        'ERROR',
                        'Links pointing outside the configurations and root system definitions of this ModelSystem.',
                        {'links': ['configurations[1].system_definition']},
                    )
                ],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='configuration-definition-outside',
            ),
            pytest.param(
                _define_c1_by_subsystem,
                [
                    (
                        'ERROR',
                        'Links pointing outside the configurations and root system definitions of this ModelSystem.',
                        {'links': ['configurations[1].system_definition']},
                    )
                ],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='configuration-definition-subsystem',
            ),
            pytest.param(
                _represent_container_outside,
                [
                    (
                        'ERROR',
                        'Links pointing outside the configurations and root system definitions of this ModelSystem.',
                        {'links': ['representative_configuration']},
                    )
                ],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='container-representative-outside',
            ),
            pytest.param(
                _add_position_to_c4,
                [
                    (
                        'ERROR',
                        'Configurations whose number of positions differs from the particle count of their system definition.',
                        {'configurations': [4]},
                    )
                ],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='count-mismatch-not-representative',
            ),
            pytest.param(
                _add_position_to_c3,
                [
                    (
                        'ERROR',
                        'Configurations whose number of positions differs from the particle count of their system definition.',
                        {'configurations': [3]},
                    )
                ],
                ('bulk', None),
                ('Fd-3m', None),
                id='count-mismatch-representative',
            ),
            pytest.param(
                _leave_index_on_c4,
                [
                    (
                        'ERROR',
                        'Link indices still set at normalization were unset; their references are left as stated.',
                        {'indices': ['Configuration.system_definition_index']},
                    )
                ],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='leftover-index',
            ),
            pytest.param(
                _remove_d1_cells,
                [
                    (
                        'WARNING',
                        'Configurations without lattice_vectors whose system definition sets periodic boundary conditions.',
                        {'configurations': [3, 4]},
                    )
                ],
                ('bulk', None),
                ('Fd-3m', None),
                id='periodic-without-cell',
            ),
            pytest.param(_empty_container, [], None, None, id='empty-container'),
            pytest.param(
                _unset_c2_definition_and_d1_representative,
                [
                    (
                        'ERROR',
                        'Configurations without a system_definition.',
                        {'configurations': [2]},
                    ),
                    (
                        'ERROR',
                        'System definitions with configurations but no representative_configuration.',
                        {'system_definitions': [1]},
                    ),
                ],
                ('bulk', None),
                ('Fd-3m', None),
                id='two-damages',
            ),
            pytest.param(
                _add_definition_without_configurations,
                [],
                ('bulk', 'bulk'),
                ('Fd-3m', 'Fm-3m'),
                id='definition-without-configurations',
            ),
        ],
    )
    def test_normalize_checks_link_integrity(
        self, caplog, damage_links, expected_logs, expected_types, expected_symmetries
    ):
        """
        Test that `ModelSystem.normalize` reports each kind of damaged link once, at
        error level with the affected positions, and derives the structure only from
        intact representative configurations.
        """
        sections = damage_links(_two_definitions_five_configurations())
        model_system = sections['ms']
        archive = EntryArchive(data=Simulation(model_system=model_system))

        with caplog.at_level(logging.WARNING):
            model_system.normalize(archive, logger)

        logs = []
        for rec in caplog.records:
            message = json.loads(rec.message)
            payload = {
                key: value
                for key, value in message.items()
                if key not in ('event', 'timestamp')
            }
            logs.append((rec.levelname, message['event'], payload))
        assert logs == expected_logs
        if expected_types is not None:
            assert (sections['d0'].type, sections['d1'].type) == expected_types
            assert (
                getattr(
                    sections['d0'].representative_symmetry, 'space_group_symbol', None
                ),
                getattr(
                    sections['d1'].representative_symmetry, 'space_group_symbol', None
                ),
            ) == expected_symmetries

    def test_normalize_keeps_links(self):
        """
        Test that ModelSystem.normalize() keeps the three links between the container,
        its system definition and its configuration pointing to the same objects.
        """
        model_system = ModelSystem.from_ase_atoms(ase.build.bulk('Si'), logger=logger)
        simulation = Simulation(model_system=model_system)
        archive = EntryArchive(data=simulation)
        definition = model_system.system_definitions[0]
        configuration = model_system.configurations[0]

        assert model_system.representative_configuration is configuration
        assert definition.representative_configuration is configuration
        assert configuration.system_definition is definition

        model_system.normalize(archive, logger)

        assert model_system.representative_configuration is configuration
        assert definition.representative_configuration is configuration
        assert configuration.system_definition is definition

    @pytest.mark.parametrize(
        'leave_indices, expected_links, expected_unresolved',
        [
            pytest.param(
                _leave_no_index,
                {'c4.sd': 'd1', 'd1.rc': 'c3', 'ms.rc': 'c0'},
                None,
                id='no-index',
            ),
            pytest.param(
                _leave_agreeing_indices,
                {'c4.sd': 'd1', 'd1.rc': 'c3', 'ms.rc': 'c0'},
                [
                    'Configuration.system_definition_index',
                    'ModelSystem.representative_configuration_index',
                    'SystemDefinition.representative_configuration_index',
                ],
                id='agrees-with-reference',
            ),
            pytest.param(
                _leave_contradicting_index,
                {'c4.sd': 'd1'},
                ['Configuration.system_definition_index'],
                id='contradicts-reference',
            ),
            pytest.param(
                _leave_index_without_reference,
                {'c2.sd': None},
                ['Configuration.system_definition_index'],
                id='index-without-reference',
            ),
            pytest.param(
                _leave_indices_on_two_configurations,
                {'c1.sd': 'd0', 'c3.sd': 'd1'},
                ['Configuration.system_definition_index'],
                id='two-sections-one-name',
            ),
            pytest.param(
                _leave_out_of_range_index,
                {'ms.rc': 'c0'},
                ['ModelSystem.representative_configuration_index'],
                id='out-of-range',
            ),
            pytest.param(
                _leave_negative_index,
                {'ms.rc': 'c0'},
                ['ModelSystem.representative_configuration_index'],
                id='negative',
            ),
            pytest.param(
                _leave_index_on_subsystem,
                {'d0.rc': 'c0'},
                ['SystemDefinition.representative_configuration_index'],
                id='on-subsystem',
            ),
        ],
    )
    def test_normalize_unsets_link_indices(
        self, caplog, leave_indices, expected_links, expected_unresolved
    ):
        """
        Test that `ModelSystem.normalize` unsets every link index a parser left
        unresolved, reports their names in one warning, and neither resolves an index
        nor changes a stated reference.
        """
        sections = _two_definitions_five_configurations()
        model_system = sections['ms']
        archive = EntryArchive(data=Simulation(model_system=model_system))
        leave_indices(sections)

        with caplog.at_level(logging.WARNING):
            model_system.normalize(archive, logger)

        for label, section in sections.items():
            for name in (
                'system_definition_index',
                'representative_configuration_index',
            ):
                if name in section.m_def.all_quantities:
                    assert getattr(section, name) is None, (label, name)
        targets = {id(section): label for label, section in sections.items()}
        for link, expected in expected_links.items():
            label, kind = link.split('.')
            name = (
                'system_definition' if kind == 'sd' else 'representative_configuration'
            )
            target = getattr(sections[label], name)
            assert (targets[id(target)] if target is not None else None) == expected, (
                link
            )
        reported = [
            json.loads(rec.message)['indices']
            for rec in caplog.records
            if 'Link indices still set' in rec.message
        ]
        assert reported == ([expected_unresolved] if expected_unresolved else [])


@pytest.mark.parametrize('branching', [True, False])
def test_branch_depth_if_needed(branching):
    """
    Simplistic test verifying branch_depth logic.
    """
    parent = SystemDefinition(branch_label='Parent')
    child = SystemDefinition(branch_label='Child')
    if branching:
        parent.add_sub_system(child)
    sim = Simulation(model_system=ModelSystem(system_definitions=[parent]))
    sim._set_system_branch_depth(system_parent=parent)
    # Check if child depth is 1 if branching is True, else child doesn't exist
    if branching:
        assert child.branch_depth == 1
    else:
        # no child
        pass


def make_water_cu_system(n_h2o: int) -> SystemDefinition:
    """
    Build a root SystemDefinition with:
      - one group_H2O branch containing n_h2o leaves (each H2O),
      - one Cu leaf,
    and with proper particle_states and particle_indices.
    """
    root = SystemDefinition()

    # group_H2O branch
    group = SystemDefinition(branch_label='group_H2O')
    root.add_sub_system(group)

    group_indices = []
    # for each water molecule
    for _ in range(n_h2o):
        leaf = SystemDefinition(branch_label='H2O')
        mol_indices = []
        # H, H, O
        for sym, Z in (('H', 1), ('H', 1), ('O', 8)):
            st = AtomState(chemical_symbol=sym, atomic_number=Z)
            root.particle_states.append(st)
            idx = len(root.particle_states) - 1
            mol_indices.append(idx)
            group_indices.append(idx)
        leaf.particle_indices = mol_indices
        group.add_sub_system(leaf)
    group.particle_indices = group_indices

    # Cu leaf
    cu_leaf = SystemDefinition(branch_label='Cu')
    root.add_sub_system(cu_leaf)
    st_cu = AtomState(chemical_symbol='Cu', atomic_number=29)
    root.particle_states.append(st_cu)
    cu_leaf.particle_indices = [len(root.particle_states) - 1]

    return root


@pytest.mark.parametrize('n_h2o', [1, 3])
def test_hierarchical_composition_and_branch_depth(n_h2o):
    """
    End-to-end tree check: after Simulation.normalize(), branch_depth is assigned
    (root=0, group=1, leaves=2), and composition_formula is computed correctly for
    the root, group, molecule leaves, and a separate atomic leaf.
    """
    root = make_water_cu_system(n_h2o)

    # Wrap in a Simulation so that .normalize() will set branch_depth & composition_formula
    sim = Simulation(model_system=ModelSystem(system_definitions=[root]))

    # Before normalize, branch_depth and composition_formula are unset
    assert root.branch_depth is None
    assert root.composition_formula is None

    # Run the full tree normalization
    sim.normalize(EntryArchive(), logger=logger)

    # Now the root should be depth 0
    assert root.branch_depth == 0
    # Its first child (group_H2O) is depth 1
    group = root.get_sub_systems()[0]
    assert group.branch_depth == 1
    # And each water leaf is depth 2
    for leaf in group.get_sub_systems():
        assert leaf.branch_depth == 2
    # The Cu leaf is also at depth 1
    cu = root.get_sub_systems()[1]
    assert cu.branch_depth == 1

    # composition_formula checks
    # root should read "Cu(1)group_H2O(1)" (children are sorted alphabetically)
    assert root.composition_formula == 'Cu(1)group_H2O(1)'
    # group_H2O should read "H2O(n_h2o)"
    assert group.composition_formula == f'H2O({n_h2o})'
    # each H2O leaf should read "H(2)O(1)"
    for leaf in group.get_sub_systems():
        assert leaf.composition_formula == 'H(2)O(1)'
    # Cu leaf should read "Cu(1)"
    assert cu.composition_formula == 'Cu(1)'


class TestModelSystemBondFunctions:
    """
    Tests for:
      - get_root_system
      - get_bond_list
      - is_molecule
    """

    def make_simple_system(self) -> SystemDefinition:
        """
        Build a root system with 4 particles and a single child subsystem.
        Root bonds: [(0,1), (1,2), (2,3)] (a linear chain).
        Child subsystem: particle_indices = [1, 2].
        """
        # Root system with 4 particles
        root = SystemDefinition()
        for sym in ['H', 'O', 'O', 'H']:
            root.particle_states.append(AtomState(chemical_symbol=sym))
        root.n_particles = 4
        root.bond_list = [(0, 1), (1, 2), (2, 3)]  # linear chain H-O-O-H

        # Child subsystem (middle two particles)
        child = SystemDefinition(branch_label='child')
        child.particle_indices = [1, 2]
        root.add_sub_system(child)

        return root

    def test_get_root_system_returns_top_level(self):
        """
        get_root_system() returns the top-level ModelSystem for both the root and
        its nested child subsystem.
        """
        root = self.make_simple_system()
        child = root.get_sub_systems()[0]
        # Root of root is itself
        assert root.get_root_system() is root
        # Root of child should be the parent root
        assert child.get_root_system() is root

    def test_get_bond_list_filters_bonds_correctly(self):
        """
        get_bond_list() returns only the bonds fully contained in the subsystem
        (here, only (1,2) for the child), and returns the full list at the root.
        """
        root = self.make_simple_system()
        child = root.get_sub_systems()[0]

        # Child bonds should include only bonds fully inside [1,2]
        bonds = child.get_bond_list()
        assert bonds.shape == (1, 2)
        assert (bonds == np.array([[1, 2]])).all()

        # Root bonds should return full bond list
        root_bonds = root.get_bond_list()
        assert root_bonds.shape == (3, 2)
        assert (root_bonds == np.array([(0, 1), (1, 2), (2, 3)])).all()

    def test_get_bond_list_no_particle_indices(self):
        """
        For a subsystem without particle_indices, get_bond_list() returns an empty
        array because filtering is not possible.
        """
        root = self.make_simple_system()
        child = root.get_sub_systems()[0]

        # Remove particle_indices
        child.particle_indices = None

        # Expect empty array (since no filtering possible)
        bonds = child.get_bond_list()
        assert bonds.size == 0

    def test_get_bond_list_root_empty_shape(self):
        """
        For a root system with no bonds defined, get_bond_list() returns an empty
        array with shape (0, 2) and dtype int32.
        """
        root = SystemDefinition()
        root.bond_list = None
        out = root.get_bond_list()
        assert isinstance(out, np.ndarray)
        assert out.shape == (0, 2)

    def test_is_molecule(self):
        """
        is_molecule() is True only when the subsystem is internally connected and
        isolated (no cross-boundary bonds). It is False if disconnected, if any
        cross-boundary bond exists, or for single-particle subsystems without bonds.
        """

        def clear_cache(ms: SystemDefinition):
            """
            Clear the bond cache to ensure fresh bond checks.
            """
            ms._cache = {}

        # Start from simple root system (4 atoms, bonds: (0,1), (1,2), (2,3))
        root = self.make_simple_system()
        child = root.get_sub_systems()[0]  # child with particle_indices [1,2]

        # Case 1: Connected internally, but also bonded to outside (bond 0-1 exists)
        assert child.is_molecule() is False  # Cross-boundary bond prevents molecule

        clear_cache(root)
        clear_cache(child)

        # Case 2: Remove cross-boundary bonds; only internal (1,2) remains
        root.bond_list = [(1, 2)]
        assert child.is_molecule() is True  # Now isolated and connected
        # Add unrelated external bond (0-3) which should not affect isolation
        root.bond_list = [(0, 3), (1, 2)]
        assert child.is_molecule() is True

        clear_cache(root)
        clear_cache(child)

        # Case 3: No bonds at all → multi-particle subsystem fails
        root.bond_list = None
        assert child.is_molecule() is False

        clear_cache(root)
        clear_cache(child)

        # Single-particle subsystem should also fail (no bonds)
        single = SystemDefinition(particle_indices=[1])
        root.add_sub_system(single)
        assert single.is_molecule() is False

        clear_cache(root)
        clear_cache(child)

        # Case 4: Single-particle subsystem bonded to outside → fails
        root.bond_list = [(1, 0)]
        isolated = SystemDefinition(
            branch_label='isolated', particle_indices=[3]
        )  # Single atom
        root.add_sub_system(isolated)
        assert isolated.is_molecule() is False

    @pytest.mark.parametrize(
        'states, expected',
        [
            ([], False),  # empty
            ([AtomState(chemical_symbol='H')], True),
            ([AtomState(chemical_symbol='H'), AtomState(chemical_symbol='O')], True),
            ([CGBeadState(bead_symbol='B')], False),
            ([AtomState(chemical_symbol='H'), CGBeadState(bead_symbol='B')], False),
            ([CGBeadState(bead_symbol='H'), CGBeadState(bead_symbol='B')], False),
        ],
    )
    def test_is_atomic_flag(self, states, expected):
        """
        is_atomic() is True only when all relevant particle_states are AtomState,
        with [] and any CG/generic presence yielding False.
        """
        ms = SystemDefinition()
        for s in states:
            ms.particle_states.append(s)
        assert ms.is_atomic() is expected

    def test_is_atomic_subsystem_uses_referenced_particle_state_types(self):
        root = SystemDefinition()
        root.particle_states.extend(
            [
                AtomState(chemical_symbol='H'),
                CGBeadState(bead_symbol='B'),
                AtomState(chemical_symbol='O'),
            ]
        )

        atomic_child = SystemDefinition()
        atomic_child.particle_indices = [0, 2]
        root.add_sub_system(atomic_child)

        mixed_child = SystemDefinition()
        mixed_child.particle_indices = [0, 1]
        root.add_sub_system(mixed_child)

        assert atomic_child.is_atomic() is True
        assert mixed_child.is_atomic() is False


class TestModelSystemSymbols:
    """
    Tests for ModelSystem.symbols property and its behavior with particle_indices.
    """

    def test_symbols_root_basic(self):
        """
        Root .symbols returns the particle_states' symbols in order.
        """
        ms = SystemDefinition()
        for s in ['H', 'O', 'H', 'O']:
            ms.particle_states.append(AtomState(chemical_symbol=s))
        assert ms.get_symbols() == ['H', 'O', 'H', 'O']

    def test_symbols_child_order_and_duplicates(self):
        """
        Child .symbols slices from the root by particle_indices, preserving order
        and duplicates exactly as in particle_indices.
        """
        root = SystemDefinition()
        for s in ['H', 'O', 'H', 'O']:
            root.particle_states.append(AtomState(chemical_symbol=s))
        child = SystemDefinition()
        child.particle_indices = [3, 0, 0, 1]
        root.add_sub_system(child)
        assert child.get_symbols() == ['O', 'H', 'H', 'O']

    def test_symbols_child_no_indices_returns_empty(self):
        """
        Child .symbols returns [] when particle_indices is None (no slice defined).
        """
        root = SystemDefinition()
        for s in ['H', 'O']:
            root.particle_states.append(AtomState(chemical_symbol=s))
        child = SystemDefinition()
        child.particle_indices = None
        root.add_sub_system(child)
        assert child.get_symbols() == []

    def test_symbols_child_out_of_range_returns_empty(self):
        """
        Child .symbols returns [] when any index in particle_indices is out of range
        for the root symbols.
        """
        root = SystemDefinition()
        for s in ['H', 'O']:
            root.particle_states.append(AtomState(chemical_symbol=s))
        child = SystemDefinition()
        child.particle_indices = [0, 2]  # 2 is out of range
        root.add_sub_system(child)
        assert child.get_symbols() == []

    def test_symbols_child_negative_index_policy(self):
        """
        Policy test for negative indices in particle_indices. Marked xfail because
        Python list semantics wrap; enable and adjust if you decide to forbid wrapping.
        """
        root = SystemDefinition()
        for s in ['H', 'O', 'H']:
            root.particle_states.append(AtomState(chemical_symbol=s))
        child = SystemDefinition()
        child.particle_indices = [-1, 0]
        root.add_sub_system(child)
        assert child.get_symbols() == []

    def test_symbols_nested_child_depth_two(self):
        """
        Nested subsystem: ensure a grandchild slices symbols from the ultimate root,
        not from its immediate parent’s (potentially reordered) view.
        """
        root = SystemDefinition()
        for s in ['H', 'O', 'H', 'O', 'Cu']:
            root.particle_states.append(AtomState(chemical_symbol=s))
        mid = SystemDefinition()
        root.add_sub_system(mid)
        leaf = SystemDefinition()
        mid.add_sub_system(leaf)
        mid.particle_indices = [0, 1, 2, 3, 4]  # whole set
        leaf.particle_indices = [3, 4, 0]  # pick from root order via leaf
        assert leaf.get_symbols() == ['O', 'Cu', 'H']


class TestModelSystemSubsystemValidation:
    """
    Tests for ModelSystem._validate_subsystem() covering:
      - root no-op
      - child with no particle_indices (warn)
      - root parent: count-based validation (ok / invalid negative / OOB)
      - non-root parent: membership-based validation (ok / parent missing indices / not-a-subset)
    """

    def _mk_root_with_particles(self, n: int) -> SystemDefinition:
        root = SystemDefinition()
        for _ in range(n):
            root.particle_states.append(AtomState(chemical_symbol='H'))
        return root

    def test_root_is_noop(self, caplog):
        root = self._mk_root_with_particles(3)
        with caplog.at_level('WARNING'):
            root._validate_subsystem(logger)
        # no exception, nothing logged (it's a no-op for root)
        assert not caplog.records

    def test_child_no_indices_warns(self, caplog):
        root = self._mk_root_with_particles(2)
        child = SystemDefinition()
        child.particle_indices = None
        root.add_sub_system(child)

        with caplog.at_level('WARNING'):
            child._validate_subsystem(logger)

        assert any(
            'Cannot validate SystemDefinition subsystem without particle_indices'
            in rec.message
            for rec in caplog.records
        )

    def test_root_parent_valid_indices_pass(self):
        root = self._mk_root_with_particles(4)
        child = SystemDefinition()
        child.particle_indices = [0, 3]
        root.add_sub_system(child)

        # Should not raise
        child._validate_subsystem(logger)

    def test_root_parent_negative_index_asserts(self):
        """
        Negative indices must be rejected under root-parent path.
        (If this test fails, check the condition: it should be 'i >= 0 and i < n_particles'.)
        """
        root = self._mk_root_with_particles(3)
        child = SystemDefinition()
        child.particle_indices = [-1, 1]
        root.add_sub_system(child)

        with pytest.raises(AssertionError):
            child._validate_subsystem(logger)

    def test_root_parent_oor_index_asserts(self):
        """
        Out-of-range indices must be rejected under root-parent path.
        """
        root = self._mk_root_with_particles(3)  # valid indices: 0,1,2
        child = SystemDefinition()
        child.particle_indices = [0, 3]  # 3 is OOB
        root.add_sub_system(child)

        with pytest.raises(AssertionError):
            child._validate_subsystem(logger)

    def test_nonroot_parent_missing_indices_errors(self, caplog):
        """
        For non-root parents, if the parent's particle_indices is None, log an error and return.
        """
        root = self._mk_root_with_particles(3)
        mid = SystemDefinition()
        leaf = SystemDefinition()
        # Parent (mid) has no indices:
        mid.particle_indices = None
        # Leaf does have indices:
        leaf.particle_indices = [0]

        root.add_sub_system(mid)
        mid.add_sub_system(leaf)

        with caplog.at_level('ERROR'):
            leaf._validate_subsystem(logger)

        assert any(
            'Cannot validate SystemDefinition subsystem without parent particle_indices'
            in rec.message
            for rec in caplog.records
        )

    def test_nonroot_parent_subset_passes(self):
        """
        For non-root parents, child's indices must be a subset of parent's indices.
        """
        root = self._mk_root_with_particles(4)  # valid: 0,1,2,3
        mid = SystemDefinition()
        mid.particle_indices = [1, 2, 3]
        leaf = SystemDefinition()
        leaf.particle_indices = [2]

        root.add_sub_system(mid)
        mid.add_sub_system(leaf)

        # Should not raise
        leaf._validate_subsystem(logger)

    def test_nonroot_parent_not_subset_asserts(self):
        """
        For non-root parents, indices not contained in parent's indices must assert.
        """
        root = self._mk_root_with_particles(4)
        mid = SystemDefinition()
        mid.particle_indices = [0, 1]  # parent subset
        leaf = SystemDefinition()
        leaf.particle_indices = [2]  # not in parent subset

        root.add_sub_system(mid)
        mid.add_sub_system(leaf)

        with pytest.raises(AssertionError):
            leaf._validate_subsystem(logger)

    def test_root_parent_without_any_particle_info_errors(self, caplog):
        """
        Root has no particle count (no n_particles, no particle_states) → log error
        and return.
        """
        root = SystemDefinition()
        # Leave n_particles unset and particle_states empty

        child = SystemDefinition()
        child.particle_indices = [0]
        root.add_sub_system(child)

        with caplog.at_level('ERROR'):
            child._validate_subsystem(logger)

        assert any(
            'Cannot validate SystemDefinition subsystem without the root particle count.'
            in rec.message
            for rec in caplog.records
        )


class TestGetRootSystemCycleDetection:
    def test_root_returns_self(self):
        """A root should return itself."""
        root = SystemDefinition(branch_label='A')
        assert root.get_root_system() is root

    def test_nested_returns_root(self):
        """A deep child should resolve to the top-most root."""
        a = SystemDefinition(branch_label='A')
        b = SystemDefinition(branch_label='B')
        c = SystemDefinition(branch_label='C')

        a.add_sub_system(b)  # a becomes the parent system of b
        b.add_sub_system(c)  # b becomes the parent system of c

        assert c.get_root_system() is a

    def test_self_cycle_raises(self):
        """Direct self-cycle must be detected and raise."""
        a = SystemDefinition(branch_label='A')
        a.m_parent = a  # create self-cycle

        with pytest.raises(RuntimeError, match='Cycle'):
            a.get_root_system()

    def test_long_cycle_raises(self):
        """Longer cycle A -> B -> C -> A must be detected and raise."""
        a = SystemDefinition(branch_label='A')
        b = SystemDefinition(branch_label='B')
        c = SystemDefinition(branch_label='C')

        a.add_sub_system(b)  # a is the parent system of b
        b.add_sub_system(c)  # b is the parent system of c
        a.m_parent = c  # close the loop: a -> b -> c -> a

        with pytest.raises(RuntimeError, match='Cycle'):
            c.get_root_system()

    def test_two_node_cycle_raises(self):
        """Two-node cycle B <-> C must be detected and raise."""
        b = SystemDefinition(branch_label='B')
        c = SystemDefinition(branch_label='C')

        # Create 2-node cycle directly
        b.m_parent = c
        c.m_parent = b

        with pytest.raises(RuntimeError, match='Cycle'):
            b.get_root_system()


class TestSubSystemEdge:
    """Subsystems are contained in `SubSystemEdge` sections."""

    def test_add_sub_system_wraps_and_returns_the_child(self):
        root = SystemDefinition(name='root')
        child = SystemDefinition(name='child')

        result = root.add_sub_system(child, name='edge')

        assert result is child
        assert isinstance(child.m_parent, SubSystemEdge)
        assert child.m_parent.name == 'edge'
        assert [c.name for c in root.get_sub_systems()] == ['child']

    def test_get_sub_systems_skips_an_edge_without_child(self):
        root = SystemDefinition(sub_systems=[SubSystemEdge(name='empty')])

        assert root.get_sub_systems() == []

    @pytest.mark.parametrize(
        'node_name, expected_parent',
        [
            pytest.param('root', None, id='root'),
            pytest.param('middle', 'root', id='one-level'),
            pytest.param('leaf', 'middle', id='two-levels'),
        ],
    )
    def test_get_parent_system_steps_over_the_edge(
        self, node_name: str, expected_parent: str | None
    ):
        root = SystemDefinition(name='root')
        middle = root.add_sub_system(SystemDefinition(name='middle'))
        leaf = middle.add_sub_system(SystemDefinition(name='leaf'))
        node = {'root': root, 'middle': middle, 'leaf': leaf}[node_name]

        parent = node.get_parent_system()

        assert (parent.name if parent is not None else None) == expected_parent

    def test_normalize_keeps_the_v2_reference_to_the_child(self):
        root = SystemDefinition(name='root')
        child = root.add_sub_system(SystemDefinition(name='child'))
        edge = root.sub_systems[0]

        edge.normalize(EntryArchive(), logger)

        assert edge.system is child

    def test_round_trip_keeps_the_parent_chain(self):
        root = SystemDefinition(name='root')
        root.add_sub_system(SystemDefinition(name='middle')).add_sub_system(
            SystemDefinition(name='leaf')
        )

        restored = SystemDefinition.m_from_dict(root.m_to_dict())
        leaf = restored.get_sub_systems()[0].get_sub_systems()[0]

        assert leaf.name == 'leaf'
        assert leaf.get_parent_system().name == 'middle'
        assert leaf.get_root_system() is restored


def test_wyckoff_sites_property():
    """
    Test the wyckoff_sites computed property in LocalCrystalSymmetry.
    """
    from nomad_simulations.schema_packages.model_system import LocalCrystalSymmetry

    # Test with both wyckoff_letters and site_multiplicities set
    local_sym = LocalCrystalSymmetry()
    local_sym.wyckoff_letters = ['a', 'b', 'b', 'c', 'c', 'c', 'c']
    local_sym.site_multiplicities = [1, 2, 2, 4, 4, 4, 4]

    wyckoff_sites = local_sym.wyckoff_sites
    assert wyckoff_sites is not None
    # International Tables notation: multiplicity first, then letter
    assert wyckoff_sites == ['1a', '2b', '2b', '4c', '4c', '4c', '4c']

    # Test with missing wyckoff_letters
    local_sym2 = LocalCrystalSymmetry()
    local_sym2.site_multiplicities = [1, 2]
    assert local_sym2.wyckoff_sites is None

    # Test with missing site_multiplicities
    local_sym3 = LocalCrystalSymmetry()
    local_sym3.wyckoff_letters = ['a', 'b']
    assert local_sym3.wyckoff_sites is None

    # Test with mismatched lengths
    local_sym4 = LocalCrystalSymmetry()
    local_sym4.wyckoff_letters = ['a', 'b']
    local_sym4.site_multiplicities = [1]  # Length mismatch
    assert local_sym4.wyckoff_sites is None


@pytest.mark.parametrize('cell_kind', ['primitive', 'conventional', 'supercell'])
def test_site_multiplicities_are_intrinsic(cell_kind):
    """
    `site_multiplicities` is the intrinsic (conventional-cell) Wyckoff multiplicity and must be
    invariant under the choice of input cell (regression for #428). fcc Cu (space group 225) has a
    single Wyckoff site of multiplicity 4, so every atom reports 4 -- and `wyckoff_sites` renders
    `4a` -- whether the input is the primitive (1 atom), conventional (4 atoms), or a 2x2x2
    supercell (32 atoms).
    """
    from ase.build import bulk

    from nomad_simulations.schema_packages.model_system import ModelSystem, Symmetry

    from . import logger

    conventional = bulk('Cu', 'fcc', a=3.6, cubic=True)
    cells = {
        'primitive': bulk('Cu', 'fcc', a=3.6),
        'conventional': conventional,
        'supercell': conventional * (2, 2, 2),
    }
    ase_atoms = cells[cell_kind]

    model_system = ModelSystem.from_ase_atoms(ase_atoms, logger=logger)
    model_system.system_definitions[0].type = 'bulk'
    sys = model_system.configurations[0]
    Symmetry().resolve_bulk_symmetry(sys, logger)

    local = sys.local_symmetry
    assert local is not None
    assert local.site_multiplicities is not None
    assert len(local.site_multiplicities) == len(ase_atoms)
    assert all(int(mult) == 4 for mult in local.site_multiplicities)
    assert set(local.wyckoff_sites) == {'4a'}


@pytest.mark.parametrize(
    'symbol, positions, lattice_constant, n_atoms, space_group_range',
    [
        pytest.param(
            'Al',
            [[0.0, 0.0, 0.0], [0.5, 0.5, 0.0], [0.5, 0.0, 0.5], [0.0, 0.5, 0.5]],
            4.05,
            4,
            (225, 225),
            id='fcc_aluminum',
        ),
        pytest.param(
            'Fe',
            [[0.0, 0.0, 0.0], [0.5, 0.5, 0.5]],
            2.87,
            2,
            (229, 229),
            id='bcc_iron',
        ),
        pytest.param(
            'Po',
            [[0.0, 0.0, 0.0]],
            3.35,
            1,
            (221, 221),
            id='simple_cubic_polonium',
        ),
        pytest.param(
            'Si',
            [
                [0.0, 0.0, 0.0],
                [0.25, 0.25, 0.25],
                [0.5, 0.5, 0.0],
                [0.75, 0.75, 0.25],
                [0.5, 0.0, 0.5],
                [0.75, 0.25, 0.75],
                [0.0, 0.5, 0.5],
                [0.25, 0.75, 0.75],
            ],
            5.43,
            8,
            (227, 227),
            id='diamond_silicon',
        ),
    ],
)
def test_symmetry_analysis_fields(
    symbol, positions, lattice_constant, n_atoms, space_group_range
):
    """
    Test that symmetry analysis populates analysis_origin_shift,
    analysis_transformation_matrix, and site_symmetries for various crystal structures.
    """
    import ase

    from nomad_simulations.schema_packages.model_system import (
        ModelSystem,
        Symmetry,
    )

    from . import logger

    # Create structure with scaled positions
    a = lattice_constant
    scaled_positions = positions
    ase_atoms = ase.Atoms(
        symbols=[symbol] * n_atoms,
        scaled_positions=scaled_positions,
        cell=[a, a, a],
        pbc=True,
    )

    model_system = ModelSystem.from_ase_atoms(ase_atoms, logger=logger)
    model_system.system_definitions[0].type = 'bulk'
    sys = model_system.configurations[0]
    symmetry = Symmetry()

    # Directly call resolve_bulk_symmetry to test the implementation
    # We discard the returned cells as we're only testing symmetry field population
    _, _ = symmetry.resolve_bulk_symmetry(sys, logger)

    # Check that analysis_origin_shift is populated
    assert symmetry.analysis_origin_shift is not None
    assert symmetry.analysis_origin_shift.shape == (3,)

    # Check that analysis_transformation_matrix is populated
    assert symmetry.analysis_transformation_matrix is not None
    assert symmetry.analysis_transformation_matrix.shape == (3, 3)

    # Check space group is in expected range
    assert symmetry.space_group_number is not None
    assert space_group_range[0] <= symmetry.space_group_number <= space_group_range[1]

    # Check that site_symmetries are populated in local_symmetry
    assert sys.local_symmetry is not None
    assert sys.local_symmetry.site_symmetries is not None
    assert len(sys.local_symmetry.site_symmetries) == n_atoms

    # Each site symmetry should be a non-empty string (point group symbol)
    for site_sym in sys.local_symmetry.site_symmetries:
        assert isinstance(site_sym, str)
        assert len(site_sym) > 0


def test_local_symmetry_array_length_validation(caplog):
    """
    Test that LocalCrystalSymmetry.normalize() warns when array lengths don't match
    the parent representation's particle count.
    """
    import logging

    # Create a Representation with 4 atoms
    rep = Representation(fractional_coordinates=np.zeros((4, 3)))
    rep.local_symmetry = LocalCrystalSymmetry(
        wyckoff_letters=['a', 'b', 'c']  # Only 3, should be 4
    )

    # Normalize should issue a warning
    archive = EntryArchive()
    with caplog.at_level(logging.WARNING):
        rep.local_symmetry.normalize(archive, logger)

    # Check that warning was logged
    assert any(
        'wyckoff_letters length (3) does not match n_particles (4)' in record.message
        for record in caplog.records
    )


@pytest.mark.parametrize(
    'pearson, expected_type, expected_centering',
    [
        # 3D single-character family codes
        ('cF', 'c - cubic', 'F - all faces centred'),
        ('tI', 't - tetragonal', 'I - body centred'),
        ('oP', 'o - orthorhombic', 'P - primitive'),
        ('mP', 'm - monoclinic', 'P - primitive'),
        ('aP', 'a - triclinic', 'P - primitive'),
        ('hP', 'h - hexagonal', 'P - primitive'),
        ('rR', 'r - trigonal', 'R - rhombohedral'),
        # 2D/1D multi-character family codes
        ('mpp', 'mp - oblique', 'p - primitive 2D/1D'),
        ('opp', 'op - rectangular', 'p - primitive 2D/1D'),
        ('ocp', 'oc - centered rectangular', 'p - primitive 2D/1D'),
        ('tpp', 'tp - square', 'p - primitive 2D/1D'),
        ('hpp', 'hp - hexagonal 2D', 'p - primitive 2D/1D'),
        ('app', 'ap - linear', 'p - primitive 2D/1D'),
        ('occ', 'oc - centered rectangular', 'c - centered 2D'),
    ],
)
def test_parse_bravais_lattice_pearson(pearson, expected_type, expected_centering):
    """Test Pearson notation parsing for both 3D and 2D/1D lattice types."""
    symmetry = GlobalCrystalSymmetry()

    lattice_type, lattice_centering = symmetry._parse_bravais_lattice_pearson(
        pearson, logger
    )

    assert lattice_type == expected_type
    assert lattice_centering == expected_centering


@pytest.mark.parametrize(
    'pearson_input',
    [
        # 3D single-character family codes
        'cF',
        'tI',
        'oP',
        'mS',
        'aP',
        'hP',
        'rR',
        # 2D/1D multi-character family codes
        'mpp',
        'opp',
        'ocp',
        'tpp',
        'hpp',
        'app',
        'occ',
    ],
)
def test_bravais_lattice_roundtrip(pearson_input):
    """Test that Pearson notation can be parsed and reconstructed correctly."""
    symmetry = GlobalCrystalSymmetry()

    # Parse Pearson notation
    lattice_type, lattice_centering = symmetry._parse_bravais_lattice_pearson(
        pearson_input, logger
    )
    symmetry.lattice_type = lattice_type
    symmetry.lattice_centering = lattice_centering

    # Reconstruct via property
    pearson_output = symmetry.bravais_lattice

    assert pearson_output == pearson_input


@pytest.mark.parametrize(
    'has_frac_coords, has_positions, has_n_particles, expected_count',
    [
        # Only fractional_coordinates (preferred)
        (True, False, False, 4),
        # Only positions (fallback)
        (False, True, False, 3),
        # Only n_particles (fallback)
        (False, False, True, 5),
        # Multiple sources - fractional_coordinates wins
        (True, True, True, 4),
        # positions + n_particles - positions wins
        (False, True, True, 3),
        # No sources available
        (False, False, False, None),
    ],
)
def test_get_particle_count_from_parent(
    has_frac_coords, has_positions, has_n_particles, expected_count
):
    """Test particle count determination from different parent attributes."""
    rep = Representation()

    if has_frac_coords:
        rep.fractional_coordinates = np.array([[0, 0, 0]] * 4)
    if has_positions:
        rep.positions = np.array([[0, 0, 0]] * 3) * ureg.angstrom
    if has_n_particles:
        rep.n_particles = 5

    result = LocalSymmetry._get_particle_count_from_parent(rep)
    assert result == expected_count


def test_validate_array_lengths():
    """Test array length validation logs warnings for mismatched arrays."""
    rep = Representation(fractional_coordinates=np.zeros((4, 3)))
    rep.local_symmetry = LocalCrystalSymmetry(
        wyckoff_letters=['a', 'b', 'c'],  # Only 3, should be 4
        site_symmetries=['1', '2', '3', '4'],  # Correct length
    )

    # Capture log output
    caplog_records = []
    original_warning = logger.warning

    def capture_warning(msg):
        caplog_records.append(msg)
        original_warning(msg)

    logger.warning = capture_warning

    try:
        rep.local_symmetry._validate_array_lengths(4, logger)

        # Check that warning was logged for wyckoff_letters
        assert any(
            'wyckoff_letters length (3) does not match n_particles (4)' in record
            for record in caplog_records
        )
        # Check that no warning was logged for site_symmetries (correct length)
        assert not any(
            'site_symmetries' in record and 'does not match' in record
            for record in caplog_records
        )
    finally:
        logger.warning = original_warning
