from types import SimpleNamespace

import numpy as np
import pytest
from nomad.datamodel import EntryArchive
from nomad.units import ureg
from structlog.testing import CapturingLogger

from nomad_simulations.schema_packages.model_system import ModelSystem
from nomad_simulations.schema_packages.numerical_settings import (
    EmpiricalDispersionKnob,
    EmpiricalDispersionSettings,
    KLinePath,
    KMesh,
    KSpaceFunctionalities,
    LocalCorrelationThreshold,
    Smearing,
)

from . import logger
from .conftest import generate_k_line_path, generate_k_space_simulation
from .data_kpoint_structures import KPOINT_STRUCTURES


def make_kpoint_model_system(
    atoms, bravais_lattice=None, representation_names=('primitive',)
):
    """
    SimpleNamespace stand-in for a normalized `ModelSystem`, exposing only what
    `resolve_high_symmetry_points` consumes: the representative configuration and
    its system definition. `to_structure_tuple` asserts it is queried with the index
    of the `primitive` representation, and returns the `(cell, scaled_positions,
    numbers)` tuple derived from the given ASE atoms.
    """
    prim_index = representation_names.index('primitive')
    structure = (
        atoms.get_cell().tolist(),
        atoms.get_scaled_positions().tolist(),
        atoms.get_atomic_numbers().tolist(),
    )

    def to_structure_tuple(representation_index, *, logger):
        assert representation_index == prim_index
        return structure

    definition = SimpleNamespace(
        representative_symmetry=(
            SimpleNamespace(bravais_lattice=bravais_lattice)
            if bravais_lattice is not None
            else None
        ),
    )
    configuration = SimpleNamespace(
        system_definition=definition,
        representations=[SimpleNamespace(name=name) for name in representation_names],
        to_structure_tuple=to_structure_tuple,
    )
    return SimpleNamespace(representative_configuration=configuration)


def unset_representative(model_system: ModelSystem) -> None:
    """
    Remove the representative configuration of the container and of its system
    definitions, so that no representative is stated.
    """
    model_system.representative_configuration = None
    for definition in model_system.system_definitions:
        definition.representative_configuration = None


class TestLocalCorrelationThreshold:
    def test_accepts_dimensionless_threshold(self):
        threshold = LocalCorrelationThreshold(
            name='TCutPNO',
            value=1.0e-7,
            applies_to='local_virtual_space',
        )

        assert threshold.value == pytest.approx(1.0e-7)
        assert threshold.applies_to == 'local_virtual_space'

    def test_accepts_unit_aware_threshold(self):
        threshold = LocalCorrelationThreshold(
            name='DistanceCutoff',
            value=8.0 * ureg.angstrom,
            applies_to='occupied_domain',
        )

        assert threshold.value.to(ureg.angstrom).magnitude == pytest.approx(8.0)
        assert threshold.applies_to == 'occupied_domain'


class TestKSpace:
    """
    Test the `KSpace` class defined in `numerical_settings.py`.
    """

    @pytest.mark.parametrize(
        'system_type, representative_stated, reciprocal_lattice_vectors, model_systems, result',
        [
            pytest.param(
                'bulk', False, None, 'default', None, id='no_representative_stated'
            ),
            pytest.param('atom', True, None, 'default', None, id='not_bulk'),
            pytest.param(
                'bulk',
                True,
                [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                'default',
                [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                id='reciprocal_lattice_vectors_given',
            ),
            # Test None model_systems case
            pytest.param('bulk', True, None, None, None, id='no_model_system'),
        ],
    )
    def test_normalize(
        self,
        system_type: str | None,
        representative_stated: bool,
        reciprocal_lattice_vectors: list[list[float]] | None,
        model_systems: str | None,
        result: list[list[float]],
    ):
        """
        Test the `normalize` method. This also test the `resolve_reciprocal_lattice_vectors` method.
        """
        simulation = generate_k_space_simulation(
            system_type=system_type,
            reciprocal_lattice_vectors=reciprocal_lattice_vectors,
        )
        if not representative_stated:
            unset_representative(simulation.model_system)
        k_space = simulation.model_method[0].numerical_settings[0]
        assert k_space.name == 'KSpace'

        # Mock m_xpath to return None if model_systems parameter is None
        if model_systems is None:

            def mock_xpath(path, dict=False):
                return None

            k_space.m_xpath = mock_xpath

        k_space.normalize(EntryArchive(), logger)
        if k_space.reciprocal_lattice_vectors is not None:
            value = k_space.reciprocal_lattice_vectors.to('1/angstrom').magnitude / (
                2 * np.pi
            )
            assert np.allclose(value, result)
        else:
            assert k_space.reciprocal_lattice_vectors == result


class TestKSpaceFunctionalities:
    """
    Test the `KSpaceFunctionalities` class defined in `numerical_settings.py`.
    """

    @pytest.mark.parametrize(
        'reciprocal_lattice_vectors, check_grid, grid, result',
        [
            (None, None, None, False),
            ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], False, None, True),
            ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], True, None, False),
            ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], True, [6, 6, 6, 4], False),
            ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], True, [6, 6, 6], True),
        ],
    )
    def test_validate_reciprocal_lattice_vectors(
        self,
        reciprocal_lattice_vectors: list[list[float]] | None,
        check_grid: bool,
        grid: list[int] | None,
        result: bool,
    ):
        """
        Test the `validate_reciprocal_lattice_vectors` method.
        """
        # Convert raw list data to pint.Quantity if not None
        rlv_quantity = (
            None
            if reciprocal_lattice_vectors is None
            else np.array(reciprocal_lattice_vectors) / ureg.angstrom
        )

        check = KSpaceFunctionalities().validate_reciprocal_lattice_vectors(
            reciprocal_lattice_vectors=rlv_quantity,
            logger=logger,
            check_grid=check_grid,
            grid=grid,
        )
        assert check == result

    @pytest.mark.parametrize(
        'model_systems_input, expected_keys',
        [
            # Valid case: model_system with proper symmetry
            # SeeKpath may return more detailed k-point labels than ASE
            pytest.param('valid', ['Gamma', 'M', 'R', 'X'], id='valid'),
            # Degenerate inputs must return None instead of raising
            pytest.param(None, None, id='no_model_system'),
            pytest.param('empty', None, id='empty_model_system'),
            pytest.param('non_representative', None, id='no_representative_stated'),
        ],
    )
    def test_resolve_high_symmetry_points(self, model_systems_input, expected_keys):
        """
        Test the `resolve_high_symmetry_points` method with valid and degenerate
        `model_system` inputs.

        Note: SeeKpath (HPKOT standard) may return more detailed labels than ASE,
        e.g., distinguishing X_1, X_2 for different X-type points in the same structure.
        We test that the essential keys are present.
        """
        if model_systems_input == 'valid':
            # `ModelSystem.normalize()` need to extract `bulk` as a type.
            simulation = generate_k_space_simulation(
                pbc=[True, True, True],
            )
            model_system = simulation.model_system
            # normalize to extract symmetry
            simulation.model_system.normalize(EntryArchive(), logger)
        elif model_systems_input == 'empty':
            model_system = ModelSystem()
        elif model_systems_input == 'non_representative':
            # Carries the `primitive` representation, so only the unset link fails
            model_system = generate_k_space_simulation(
                pbc=[True, True, True]
            ).model_system
            unset_representative(model_system)
        else:
            model_system = model_systems_input

        # Testing the functionality method
        high_symmetry_points = KSpaceFunctionalities().resolve_high_symmetry_points(
            model_system=model_system, logger=logger
        )

        if expected_keys is None:
            assert high_symmetry_points is None
        else:
            # Check that essential k-point labels are present
            for key in expected_keys:
                assert key in high_symmetry_points or any(
                    k.startswith(key) for k in high_symmetry_points.keys()
                ), (
                    f"Expected key '{key}' not found in {list(high_symmetry_points.keys())}"
                )

    @pytest.mark.parametrize(
        'bravais_lattice, cell_vectors, positions, expected_labels',
        [
            pytest.param(
                'tP',
                [[4.0, 0, 0], [0, 4.001, 0], [0, 0, 6.0]],
                [[0, 0, 0], [1.0, 1.0, 1.0]],
                [
                    'A',
                    'F',
                    'F_2',
                    'F_4',
                    'G',
                    'G_2',
                    'G_4',
                    'G_6',
                    'Gamma',
                    'H',
                    'H_2',
                    'H_4',
                    'L_2',
                    'M',
                    'V_2',
                    'Y',
                ],  # noqa: E501
                id='tetragonal_near_cubic_base',
            ),
            pytest.param(
                'hP',
                [[3.0, 0, 0], [-1.5, 2.598, 0], [0, 0, 5.0]],
                [[0, 0, 0], [1.0, 1.0, 1.0]],
                ['Gamma', 'R_2', 'T_2', 'U_2', 'V_2', 'X', 'Y', 'Y_2', 'Z'],
                id='hexagonal_cell_symmetry_broken_by_basis',
            ),
            pytest.param(
                'oS',
                [[3.0, 0, 0], [0, 4.0, 0], [0, 0, 5.0]],
                [[0, 0, 0], [1.0, 1.0, 1.0]],
                ['Gamma', 'R', 'T', 'U', 'V', 'X', 'Y', 'Z'],
                id='bug_1_non_canonical_pearson',
            ),
            pytest.param(
                'mP',
                [[3.0, 0, 0], [0, 4.0, 0.2], [0, 0, 5.0]],
                [[0, 0, 0], [1.0, 1.0, 1.0]],
                ['Gamma', 'R_2', 'T_2', 'U_2', 'V_2', 'X', 'Y', 'Y_2', 'Z'],
                id='bug_2_monoclinic_alpha_90',
            ),
            pytest.param(
                'oP',
                [[4.0, 0, 0], [0, 4.001, 0], [0, 0, 4.002]],
                [[0, 0, 0], [1.0, 1.0, 1.0]],
                [
                    'F',
                    'F_2',
                    'Gamma',
                    'H_0',
                    'H_2',
                    'H_4',
                    'H_6',
                    'L',
                    'L_2',
                    'L_4',
                    'M_0',
                    'M_2',
                    'M_4',
                    'M_6',
                    'M_8',
                    'S_0',
                    'S_2',
                    'S_4',
                    'S_6',
                    'T',
                ],  # noqa: E501
                id='bug_3_metrically_cubic',
            ),
            pytest.param(
                'oP',
                [[2.0, 0, 0], [0, 1.0, 0], [0, 0, 3.0]],
                [[0, 0, 0], [1.0, 0.5, 1.5]],
                [
                    'F_2',
                    'Gamma',
                    'J_0',
                    'L_0',
                    'M_0',
                    'R',
                    'S',
                    'SIGMA_0',
                    'T',
                    'U_0',
                    'W',
                    'X',
                    'Y_0',
                ],  # noqa: E501
                id='orthorhombic_body_centered_basis',
            ),
            pytest.param(
                'oP',
                [[5.0, 0, 0], [0, 5.001, 0], [0, 0, 5.002]],
                [[0, 0, 0], [2.5, 2.5, 2.5]],
                ['Gamma', 'H', 'N', 'P'],
                id='near_cubic_cell_bcc_basis',
            ),
            pytest.param(
                'cP',
                [[5.0, 0, 0], [0, 5.0, 0], [0, 0, 5.0]],
                [[0, 0, 0], [2.5, 2.5, 2.5]],
                ['Gamma', 'H', 'N', 'P'],
                id='cubic_cell_bcc_basis',
            ),
        ],
    )
    def test_resolve_high_symmetry_points_seekpath(
        self, bravais_lattice, cell_vectors, positions, expected_labels
    ):
        """
        SeeKpath-based resolution across lattice types, including the three bug
        scenarios from #403 and cells whose metrics suggest a different symmetry
        than the atomic basis supports. SeeKpath determines the space group from
        the full structure via spglib, so the resolved label sets reflect the
        actual crystal symmetry (HPKOT naming, including suffixed variants) and
        are locked in exactly.
        """
        from ase import Atoms

        atoms = Atoms('Si2', positions=positions, cell=cell_vectors, pbc=True)
        model_system = make_kpoint_model_system(atoms, bravais_lattice=bravais_lattice)

        high_symmetry_points = KSpaceFunctionalities().resolve_high_symmetry_points(
            model_system=model_system, logger=logger
        )

        assert high_symmetry_points is not None
        assert sorted(high_symmetry_points) == expected_labels

    def test_resolve_high_symmetry_points_symmetry_detection_failure(self, monkeypatch):
        """
        When spglib cannot detect the symmetry, `seekpath.get_path` raises
        `SymmetryDetectionError` (which does not derive from `ValueError`). The
        resolver must not crash normalization: it returns `None` with a warning.
        """
        from ase import Atoms

        from nomad_simulations.schema_packages import numerical_settings

        atoms = Atoms(
            'Si2', positions=[[0, 0, 0], [2.5, 2.5, 2.5]], cell=[5.0] * 3, pbc=True
        )
        # Forcing spglib to report no symmetry makes seekpath raise.
        monkeypatch.setattr(
            numerical_settings.spglib, 'get_symmetry_dataset', lambda *a, **k: None
        )

        high_symmetry_points = KSpaceFunctionalities().resolve_high_symmetry_points(
            model_system=make_kpoint_model_system(atoms), logger=logger
        )

        assert high_symmetry_points is None

    @pytest.mark.parametrize(
        'cell_vectors, expected_bravais, expected_chains',
        [
            pytest.param(
                np.diag([4.0] * 3).tolist(),
                'cP',
                [['GAMMA', 'X', 'M', 'GAMMA', 'R', 'X'], ['R', 'M']],
                id='cubic_canonical',
            ),
            # Non-canonical orthorhombic cell (b < a < c) from a phonopy upload:
            # ASE's canonical-cell matcher rejects this ordering, while SeeKpath
            # classifies it via spglib regardless of the lattice-vector order.
            pytest.param(
                np.diag([9.91421472, 4.39275307, 11.33757198]).tolist(),
                'oP',
                [
                    ['GAMMA', 'X', 'S', 'Y', 'GAMMA', 'Z', 'U', 'R', 'T', 'Z'],
                    ['X', 'U'],
                    ['Y', 'T'],
                    ['S', 'R'],
                ],
                id='orthorhombic_non_canonical',
            ),
        ],
    )
    def test_resolve_special_points_and_path(
        self, cell_vectors, expected_bravais, expected_chains
    ):
        """
        Test the structure-level `resolve_special_points_and_path` method: native
        HPKOT labels, `(start, end)` path pairs chained into contiguous segments,
        and points expressed in the input reciprocal basis.
        """
        structure = (cell_vectors, [[0.0, 0.0, 0.0]], [14])

        result = KSpaceFunctionalities.resolve_special_points_and_path(
            structure=structure, logger=logger
        )

        assert result is not None
        assert result['bravais_lattice'] == expected_bravais
        assert result['path'] == expected_chains
        # Native HPKOT labels at this level (no `Gamma` remapping)
        assert np.allclose(result['points']['GAMMA'], [0.0, 0.0, 0.0])
        path_labels = {label for chain in result['path'] for label in chain}
        assert path_labels <= set(result['points'])

    def test_resolve_special_points_and_path_symmetry_detection_failure(
        self, monkeypatch
    ):
        """
        `resolve_special_points_and_path` returns `None` (with a warning) instead
        of raising when spglib cannot detect the symmetry.
        """
        from nomad_simulations.schema_packages import numerical_settings

        # Forcing spglib to report no symmetry makes seekpath raise.
        monkeypatch.setattr(
            numerical_settings.spglib, 'get_symmetry_dataset', lambda *a, **k: None
        )

        result = KSpaceFunctionalities.resolve_special_points_and_path(
            structure=(np.diag([5.0] * 3).tolist(), [[0.0, 0.0, 0.0]], [14]),
            logger=logger,
        )

        assert result is None

    @pytest.mark.parametrize(
        'symbols, cell_vectors, scaled_positions, expected_points',
        [
            # SeeKpath standardizes the conventional BCC cell to its primitive
            # cell; the returned coordinates must be re-expressed in the input
            # (conventional) reciprocal basis, e.g. H = (0, 1, 0).
            pytest.param(
                'Fe2',
                [[2.87, 0, 0], [0, 2.87, 0], [0, 0, 2.87]],
                [[0, 0, 0], [0.5, 0.5, 0.5]],
                {
                    'Gamma': [0.0, 0.0, 0.0],
                    'H': [0.0, 1.0, 0.0],
                    'P': [0.5, 0.5, 0.5],
                },
                id='bcc_conventional_cell',
            ),
            # Valid FCC primitive cell with permuted lattice vectors: SeeKpath
            # re-standardizes the vector order, so the coordinates only match
            # the input basis after transformation.
            pytest.param(
                'Cu',
                [[2.03, 2.03, 0], [0, 2.03, 2.03], [2.03, 0, 2.03]],
                [[0, 0, 0]],
                {
                    'Gamma': [0.0, 0.0, 0.0],
                    'X': [0.5, 0.5, 0.0],
                    'L': [0.5, 0.5, 0.5],
                },
                id='fcc_primitive_permuted_axes',
            ),
            # BCC primitive cell rigidly rotated by 30 degrees about z: spglib
            # idealization rotates the standardized frame back to axis-aligned,
            # so the rotation must be undone via `std_rotation_matrix`.
            pytest.param(
                'Fe',
                [
                    [-1.960246, 0.525246, 1.435],
                    [1.960246, -0.525246, 1.435],
                    [0.525246, 1.960246, -1.435],
                ],
                [[0, 0, 0]],
                {
                    'Gamma': [0.0, 0.0, 0.0],
                    'H': [0.5, -0.5, 0.5],
                    'P': [0.25, 0.25, 0.25],
                },
                id='bcc_primitive_rotated_frame',
            ),
        ],
    )
    def test_resolve_high_symmetry_points_input_basis(
        self, symbols, cell_vectors, scaled_positions, expected_points
    ):
        """
        Regression test: `high_symmetry_points` must be fractional coordinates of
        the input cell's reciprocal basis (the `KSpace.reciprocal_lattice_vectors`
        contract), not of SeeKpath's standardized primitive cell.
        """
        from ase import Atoms

        atoms = Atoms(
            symbols,
            scaled_positions=scaled_positions,
            cell=cell_vectors,
            pbc=True,
        )

        # `primitive` deliberately not first: locks in that the resolver queries
        # the representation it searched for, not index 0.
        model_system = make_kpoint_model_system(
            atoms, representation_names=('original', 'primitive')
        )

        high_symmetry_points = KSpaceFunctionalities().resolve_high_symmetry_points(
            model_system=model_system, logger=logger
        )

        assert high_symmetry_points is not None
        for label, expected_coords in expected_points.items():
            assert label in high_symmetry_points
            assert np.allclose(
                high_symmetry_points[label], expected_coords, atol=1e-6
            ), (
                f'{label}: expected {expected_coords} in the input reciprocal basis, '
                f'got {high_symmetry_points[label]}'
            )

    @pytest.mark.parametrize(
        'structure_id',
        [pytest.param(key, id=key) for key in KPOINT_STRUCTURES],
    )
    def test_resolve_high_symmetry_points_reference_structures(self, structure_id):
        """
        Regression test against distilled reference structures (MagRes DB primitive
        cells) whose cell metrics suggest a higher symmetry than their actual space
        group - the failure modes reported in PR #403. Verifies that the space-group
        detection is stable and that the resolved points keep their locked-in
        fractional coordinates in the input reciprocal basis.
        """
        import spglib
        from ase import Atoms

        from nomad_simulations.schema_packages.numerical_settings import configuration

        fixture = KPOINT_STRUCTURES[structure_id]
        atoms = Atoms(
            numbers=fixture['atomic_numbers'],
            scaled_positions=fixture['scaled_positions'],
            cell=fixture['cell'],
            pbc=True,
        )

        # Guard against silent classification drift of the fixture itself, at the
        # same tolerance the resolver uses.
        dataset = spglib.get_symmetry_dataset(
            (fixture['cell'], fixture['scaled_positions'], fixture['atomic_numbers']),
            symprec=configuration.symmetry_tolerance,
        )
        assert dataset.number == fixture['spacegroup_number']

        model_system = make_kpoint_model_system(atoms)

        high_symmetry_points = KSpaceFunctionalities().resolve_high_symmetry_points(
            model_system=model_system, logger=logger
        )

        assert high_symmetry_points is not None
        assert len(high_symmetry_points) == fixture['n_high_symmetry_points']
        for label, expected_coords in fixture['expected_points'].items():
            assert label in high_symmetry_points
            assert np.allclose(
                high_symmetry_points[label], expected_coords, atol=1e-6
            ), (
                f'{structure_id}/{label}: expected {expected_coords}, '
                f'got {high_symmetry_points[label]}'
            )


@pytest.mark.parametrize(
    'subsection_kwargs, subsection_accessor, expected_attrs',
    [
        pytest.param(
            {'grid': [6, 6, 6]},
            lambda k_space: k_space.k_mesh[0],
            ['k_line_density', 'high_symmetry_points'],
            id='KMesh',
        ),
        pytest.param(
            {
                'high_symmetry_path_names': [
                    'Gamma',
                    'T',
                    'L',
                ],  # HPKOT naming for the rhombohedral (R3m) fixture structure
                'high_symmetry_path_values': None,
            },
            lambda k_space: k_space.k_line_path,
            ['high_symmetry_path_values'],
            id='KLinePath',
        ),
    ],
)
def test_kspace_subsection_normalization_order(
    subsection_kwargs, subsection_accessor, expected_attrs
):
    """
    Test that KSpace subsections (KMesh and KLinePath) can access
    reciprocal_lattice_vectors even when normalized before their parent KSpace.
    This tests the fix for issue #126.
    """
    # Create a simulation with KSpace subsection and proper lattice vectors
    # Don't pre-set reciprocal_lattice_vectors - let normalization resolve them
    simulation = generate_k_space_simulation(
        system_type='bulk',
        reciprocal_lattice_vectors=None,  # Will be resolved from ModelSystem
        lattice_vectors=[[5.0, 0.0, 0.0], [0.0, 5.0, 0.0], [0.0, 0.0, 5.0]],
        pbc=[True, True, True],
        **subsection_kwargs,
    )

    # Create archive and set simulation as root of the msection hierarchy
    archive = EntryArchive()
    archive.data = simulation

    # Normalize ModelSystem first so it's available for KSpace
    simulation.model_system.normalize(archive, logger)

    k_space = simulation.model_method[0].numerical_settings[0]
    subsection = subsection_accessor(k_space)

    # Explicitly normalize subsection before KSpace (simulating NOMAD's subsection-first order)
    # This should trigger the fix where subsection calls k_space.normalize_reciprocal_lattice_vectors()
    subsection.normalize(archive, logger)

    # Verify that reciprocal_lattice_vectors were resolved and are now available in KSpace
    assert k_space.reciprocal_lattice_vectors is not None

    # Verify that subsection successfully accessed them during normalization
    for attr in expected_attrs:
        assert getattr(subsection, attr) is not None
    # Special check for KLinePath length: every requested path name must resolve
    if 'high_symmetry_path_values' in expected_attrs:
        assert len(subsection.high_symmetry_path_values) == len(
            subsection.high_symmetry_path_names
        )


class TestKMesh:
    """
    Test the `KMesh` class defined in `numerical_settings.py`.
    """

    @pytest.mark.parametrize(
        'center, grid, result_points, result_offset',
        [
            # No `center` and `grid`
            (None, None, None, None),
            # No `grid`
            ('Gamma-centered', None, None, None),
            ('Monkhorst-Pack', None, None, None),
            # `center` is `'Gamma-centered'`
            (
                'Gamma-centered',
                [2, 2, 2],
                [
                    [0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.5],
                    [0.0, 0.5, 0.0],
                    [0.0, 0.5, 0.5],
                    [0.5, 0.0, 0.0],
                    [0.5, 0.0, 0.5],
                    [0.5, 0.5, 0.0],
                    [0.5, 0.5, 0.5],
                ],
                [0.0, 0.0, 0.0],
            ),
            (
                'Gamma-centered',
                [2, 2, 3],
                [
                    [0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.33333333],
                    [0.0, 0.0, 0.66666667],
                    [0.0, 0.5, 0.0],
                    [0.0, 0.5, 0.33333333],
                    [0.0, 0.5, 0.66666667],
                    [0.5, 0.0, 0.0],
                    [0.5, 0.0, 0.33333333],
                    [0.5, 0.0, 0.66666667],
                    [0.5, 0.5, 0.0],
                    [0.5, 0.5, 0.33333333],
                    [0.5, 0.5, 0.66666667],
                ],
                [0.0, 0.0, 0.0],
            ),
            # `center` is `'Monkhorst-Pack'`
            (
                'Monkhorst-Pack',
                [2, 2, 2],
                [
                    [-0.25, -0.25, -0.25],
                    [-0.25, -0.25, 0.25],
                    [-0.25, 0.25, -0.25],
                    [-0.25, 0.25, 0.25],
                    [0.25, -0.25, -0.25],
                    [0.25, -0.25, 0.25],
                    [0.25, 0.25, -0.25],
                    [0.25, 0.25, 0.25],
                ],
                [0.25, 0.25, 0.25],
            ),
            (
                'Monkhorst-Pack',
                [2, 2, 3],
                [
                    [-0.25, -0.25, -0.33333333],
                    [-0.25, -0.25, 0.0],
                    [-0.25, -0.25, 0.33333333],
                    [-0.25, 0.25, -0.33333333],
                    [-0.25, 0.25, 0.0],
                    [-0.25, 0.25, 0.33333333],
                    [0.25, -0.25, -0.33333333],
                    [0.25, -0.25, 0.0],
                    [0.25, -0.25, 0.33333333],
                    [0.25, 0.25, -0.33333333],
                    [0.25, 0.25, 0.0],
                    [0.25, 0.25, 0.33333333],
                ],
                [0.25, 0.25, 0],
            ),
            # Gamma-offcenter without an explicit offset
            ('Gamma-offcenter', [2, 2, 2], None, None),
            # Invalid `grid`
            ('Monkhorst-Pack', [-2, 2, 2], None, None),
        ],
    )
    def test_resolve_points_and_offset(
        self, center, grid, result_points, result_offset
    ):
        """
        Test the `resolve_points_and_offset` method.
        """
        k_mesh = KMesh(center=center)
        if grid is not None:
            k_mesh.grid = grid
        points, offset = k_mesh.resolve_points_and_offset(logger=logger)
        if points is not None:
            assert np.allclose(points, result_points)
        else:
            assert points == result_points
        if offset is not None:
            assert np.allclose(offset, result_offset)
        else:
            assert offset == result_offset

    @pytest.mark.parametrize(
        'system_type, representative_stated, grid, reciprocal_lattice_vectors, result_get_k_line_density, result_k_line_density',
        [
            pytest.param(
                'bulk',
                False,
                None,
                None,
                None,
                None,
                id='no_grid_no_reciprocal_lattice_vectors',
            ),
            pytest.param(
                'bulk',
                False,
                [6, 6, 6],
                None,
                None,
                None,
                id='no_reciprocal_lattice_vectors',
            ),
            pytest.param(
                'bulk',
                False,
                None,
                [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                None,
                None,
                id='no_grid',
            ),
            pytest.param(
                'bulk',
                False,
                [6, 6, 6],
                [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                0.954929658,
                None,
                id='no_representative_stated',
            ),
            pytest.param(
                'atom',
                True,
                [6, 6, 6],
                [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                0.954929658,
                None,
                id='not_bulk',
            ),
            pytest.param(
                'bulk',
                True,
                [6, 6, 6],
                [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                0.954929658,
                0.954929658,
                id='all_set',
            ),
        ],
    )
    def test_resolve_k_line_density(
        self,
        system_type: str | None,
        representative_stated: bool,
        grid: list[int] | None,
        reciprocal_lattice_vectors: list[list[float]] | None,
        result_get_k_line_density: float | None,
        result_k_line_density: float | None,
    ):
        """
        Test the `resolve_k_line_density` and `get_k_line_density` methods
        """
        simulation = generate_k_space_simulation(
            system_type=system_type,
            reciprocal_lattice_vectors=reciprocal_lattice_vectors,
            grid=grid,
        )
        if not representative_stated:
            unset_representative(simulation.model_system)
        k_space = simulation.model_method[0].numerical_settings[0]
        reciprocal_lattice_vectors = k_space.reciprocal_lattice_vectors
        k_mesh = k_space.k_mesh[0]
        model_system = simulation.model_system
        # Applying method `get_k_line_density`
        get_k_line_density_value = k_mesh.get_k_line_density(
            reciprocal_lattice_vectors=reciprocal_lattice_vectors, logger=logger
        )
        if get_k_line_density_value is not None:
            assert np.isclose(
                get_k_line_density_value.to('angstrom').magnitude,
                result_get_k_line_density,
            )
        else:
            assert get_k_line_density_value == result_get_k_line_density
        # Applying method `resolve_k_line_density`
        k_line_density = k_mesh.resolve_k_line_density(
            model_system=model_system,
            reciprocal_lattice_vectors=reciprocal_lattice_vectors,
            logger=logger,
        )
        if k_line_density is not None:
            assert np.isclose(
                k_line_density.to('angstrom').magnitude, result_k_line_density
            )
        else:
            assert k_line_density == result_k_line_density


class TestKLinePath:
    """
    Test the `KLinePath` class defined in `numerical_settings.py`.
    """

    @pytest.mark.parametrize(
        'high_symmetry_path_names, high_symmetry_path_values, result',
        [
            (None, None, False),
            (['Gamma', 'X', 'Y'], None, False),
            ([], [[0, 0, 0], [0.5, 0, 0], [0, 0.5, 0]], False),
            (['Gamma', 'X', 'Y'], [[0, 0, 0], [0.5, 0, 0], [0, 0.5, 0]], True),
        ],
    )
    def test_validate_high_symmetry_path(
        self,
        high_symmetry_path_names: list[str],
        high_symmetry_path_values: list[list[float]],
        result: bool,
    ):
        """
        Test the `validate_high_symmetry_path` method.
        """
        k_line_path = generate_k_line_path(
            high_symmetry_path_names=high_symmetry_path_names,
            high_symmetry_path_values=high_symmetry_path_values,
        )
        assert k_line_path.validate_high_symmetry_path(logger=logger) == result

    @pytest.mark.parametrize(
        'reciprocal_lattice_vectors, high_symmetry_path_names, result',
        [
            (None, None, []),
            ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], None, []),
            (
                [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                ['Gamma', 'X', 'R'],
                [[0, 0, 0], [0, 0.5, 0], [0.5, 0.5, 0.5]],
            ),
        ],
    )
    def test_resolve_high_symmetry_path_values(
        self,
        reciprocal_lattice_vectors: list[list[float]] | None,
        high_symmetry_path_names: list[str],
        result: list[float],
    ):
        """
        Test the `resolve_high_symmetry_path_values` method. Only testing the valid situation in which the `ModelSystem` normalization worked.
        """
        # `ModelSystem.normalize()` need to extract `bulk` as a type.
        simulation = generate_k_space_simulation(
            pbc=[True, True, True],
            reciprocal_lattice_vectors=reciprocal_lattice_vectors,
            high_symmetry_path_names=high_symmetry_path_names,
            high_symmetry_path_values=None,
        )
        model_system = simulation.model_system
        model_system.normalize(EntryArchive(), logger)  # normalize to extract symmetry

        # `KLinePath` can be understood as a `KMeshBase` section
        k_line_path = simulation.model_method[0].numerical_settings[0].k_line_path
        high_symmetry_points_values = k_line_path.resolve_high_symmetry_path_values(
            simulation.model_system, reciprocal_lattice_vectors, logger
        )
        assert high_symmetry_points_values == result

    def test_get_high_symmetry_path_norm(self, k_line_path: KLinePath):
        """
        Test the `get_high_symmetry_path_norm` method.
        """
        rlv = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1]]) * ureg('1/meter')
        high_symmetry_path_norms = k_line_path.get_high_symmetry_path_norms(
            reciprocal_lattice_vectors=rlv, logger=logger
        )
        hs_points = [0, 0.5, 0.5 + 1 / np.sqrt(2), 1 + 1 / np.sqrt(2)]
        for i, val in enumerate(hs_points):
            assert np.isclose(high_symmetry_path_norms[i], val)

    def test_resolve_points(self, k_line_path: KLinePath):
        """
        Test the `resolve_points` method.
        """
        rlv = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1]]) * ureg('1/meter')
        hs_points = [0, 0.5, 0.5 + 1 / np.sqrt(2), 1 + 1 / np.sqrt(2)]
        # Define paths
        gamma_x = np.linspace(hs_points[0], hs_points[1], num=5)
        x_y = np.linspace(hs_points[1], hs_points[2], num=5)
        y_gamma = np.linspace(hs_points[2], hs_points[3], num=5)
        points_norm = np.concatenate((gamma_x, x_y, y_gamma))
        k_line_path.resolve_points(
            points_norm=points_norm, reciprocal_lattice_vectors=rlv, logger=logger
        )
        assert len(points_norm) == len(k_line_path.points)
        points = np.array(
            [
                [0.0, 0.0, 0.0],  # 'Gamma'
                [0.125, 0.0, 0.0],
                [0.25, 0.0, 0.0],
                [0.375, 0.0, 0.0],
                [0.5, 0.0, 0.0],  # 'X'
                [0.4, 0.1, 0.0],
                [0.3, 0.2, 0.0],
                [0.2, 0.3, 0.0],
                [0.1, 0.4, 0.0],
                [0.0, 0.5, 0.0],  # 'Y'
                [0.0, 0.4, 0.0],
                [0.0, 0.3, 0.0],
                [0.0, 0.2, 0.0],
                [0.0, 0.1, 0.0],
                [0.0, 0.0, 0.0],  # 'Gamma'
            ]
        )
        assert np.allclose(k_line_path.points, points)


class TestEmpiricalDispersionSettings:
    """
    Tests for dispersion numerical settings schema:
      - typed physical constraints via EmpiricalDispersionKnob
      - container section EmpiricalDispersionSettings
    """

    def test_knobs_roundtrip_and_normalize_noop(self):
        """
        Knobs should be storable and survive normalize() unchanged
        (no special normalization is defined currently).
        """
        dns = EmpiricalDispersionSettings(
            include_c8=True,
            include_three_body_atm=False,
            partition_scheme='Hirshfeld',
            density_source='valence-only',
            knobs=[
                EmpiricalDispersionKnob(kind='s6', applies_to='pairwise', value=1.0),
                EmpiricalDispersionKnob(kind='a1', applies_to='pairwise', value=0.40),
                EmpiricalDispersionKnob(kind='a2', applies_to='pairwise', value=4.00),
            ],
        )

        dns.normalize(EntryArchive(), logger=logger)

        assert dns.include_c8 is True
        assert dns.include_three_body_atm is False
        assert dns.partition_scheme == 'Hirshfeld'
        assert dns.density_source == 'valence-only'

        assert dns.knobs is not None
        assert len(dns.knobs) == 3
        assert dns.knobs[0].kind == 's6'
        assert dns.knobs[0].applies_to == 'pairwise'
        assert dns.knobs[0].value == pytest.approx(1.0)

    @pytest.mark.parametrize(
        'include_three_body_atm, include_c8, include_c10, max_order',
        [
            (None, None, None, None),
            (True, None, None, None),
            (False, True, False, 8),
            (True, True, True, 10),
        ],
    )
    def test_switch_fields(
        self, include_three_body_atm, include_c8, include_c10, max_order
    ):
        """
        Basic storage test for the inclusion switches and max_dispersion_order.
        """
        dns = EmpiricalDispersionSettings(
            include_three_body_atm=include_three_body_atm,
            include_c8=include_c8,
            include_c10=include_c10,
            max_dispersion_order=max_order,
        )
        dns.normalize(EntryArchive(), logger=logger)

        assert dns.include_three_body_atm == include_three_body_atm
        assert dns.include_c8 == include_c8
        assert dns.include_c10 == include_c10
        assert dns.max_dispersion_order == max_order

    @pytest.mark.parametrize(
        'partition_scheme, charge_model, density_source',
        [
            (None, None, None),
            ('Hirshfeld', None, None),
            ('Hirshfeld-I', 'EEQ', 'PAW-reconstructed'),
            ('MBIS', 'CM5', 'all-electron'),
            ('MBIS', 'NPA', 'valence-only'),
        ],
    )
    def test_environment_fields(self, partition_scheme, charge_model, density_source):
        """
        Storage test for environment/charge/density-source categorical fields.
        """
        dns = EmpiricalDispersionSettings(
            partition_scheme=partition_scheme,
            charge_model=charge_model,
            density_source=density_source,
        )
        dns.normalize(EntryArchive(), logger=logger)

        assert dns.partition_scheme == partition_scheme
        assert dns.charge_model == charge_model
        assert dns.density_source == density_source

    def test_multiple_knobs_same_kind_allowed(self):
        """
        It should be allowed to store multiple knobs of the same kind if they
        apply to different contributions (or even if not, schema-wise).
        """
        dns = EmpiricalDispersionSettings(
            knobs=[
                EmpiricalDispersionKnob(
                    kind='s9', applies_to='three_body_atm', value=1.0
                ),
                EmpiricalDispersionKnob(kind='s9', applies_to='pairwise', value=0.0),
            ]
        )
        dns.normalize(EntryArchive(), logger=logger)

        assert len(dns.knobs) == 2
        assert dns.knobs[0].kind == 's9'
        assert dns.knobs[0].applies_to == 'three_body_atm'
        assert dns.knobs[1].kind == 's9'
        assert dns.knobs[1].applies_to == 'pairwise'


@pytest.mark.parametrize(
    ('kind', 'width', 'warns'),
    [
        ('Tetrahedra', 0.01, True),
        ('Tetrahedra', 0.0, True),
        ('Tetrahedra', None, False),
        ('Tetrahedra linear', 0.01, True),
        ('Tetrahedra Bloechl', 0.01, True),
        ('Tetrahedra optimized', 0.01, True),
        ('Gaussian', 0.01, False),
        ('Gaussian', None, False),
        ('Fermi-Dirac', 0.01, False),
        ('Methfessel-Paxton', 0.01, False),
        ('Methfessel-Paxton 1', 0.01, False),
        ('Methfessel-Paxton 2', 0.01, False),
        ('Marzari-Vanderbilt', 0.01, False),
        ('Square-wave', 0.01, False),
        (None, 0.01, False),
    ],
    ids=[
        'tetrahedra-with-width-warns',
        'tetrahedra-with-zero-width-warns',
        'tetrahedra-without-width',
        'tetrahedra-linear-with-width-warns',
        'tetrahedra-bloechl-with-width-warns',
        'tetrahedra-optimized-with-width-warns',
        'gaussian-with-width',
        'gaussian-without-width',
        'fermi-dirac-with-width',
        'methfessel-paxton-with-width',
        'methfessel-paxton-1-with-width',
        'methfessel-paxton-2-with-width',
        'marzari-vanderbilt-with-width',
        'square-wave-with-width',
        'no-kind-with-width',
    ],
)
def test_smearing_logs_width_for_tetrahedra(kind, width, warns):
    """
    `Smearing.normalize` logs exactly one warning, carrying the width and kind, when
    a width is set alongside any `'Tetrahedra'` kind, nothing otherwise, and keeps
    the width as parsed.
    """
    smearing = Smearing(kind=kind)
    if width is not None:
        smearing.width = width * ureg.hartree
    capturing_logger = CapturingLogger()

    smearing.normalize(EntryArchive(), logger=capturing_logger)

    expected_calls = (
        [
            (
                'warning',
                '`Smearing.width` is set to %s, but `kind` %s has no broadening.',
                (smearing.width, kind),
            )
        ]
        if warns
        else []
    )
    assert [
        (call.method_name, call.args[0], call.args[1:])
        for call in capturing_logger.calls
    ] == expected_calls
    if width is None:
        assert smearing.width is None
    else:
        assert smearing.width.to('hartree').magnitude == pytest.approx(width)
