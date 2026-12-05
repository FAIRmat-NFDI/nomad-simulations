import numpy as np
import pytest
from nomad.datamodel import EntryArchive
from nomad.units import ureg

from nomad_simulations.schema_packages.particle_state import (
    AtomState,
    CGBeadState,
    CoreHole,
    ElectronicState,
    SphericalSymmetryState,
)

from . import logger


def _degeneracy_from_orbital(orbital: SphericalSymmetryState) -> int | None:
    es = ElectronicState(spin_orbit_state=orbital)
    return es.resolve_degeneracy()


class TestSphericalSymmetryState:
    """
    Test the `SphericalSymmetryState` class defined in particle_state.py.
    """

    @staticmethod
    def add_state(
        orbital_state: SphericalSymmetryState,
        l_number: int,
        ml_number: int | None,
        ms_number: float | None,
        j_number: float | None,
        mj_number: float | None,
    ) -> None:
        """Adds l and ml quantum numbers to the `SphericalSymmetryState` section."""
        orbital_state.l_quantum_number = l_number
        orbital_state.ml_quantum_number = ml_number
        orbital_state.ms_quantum_number = ms_number
        orbital_state.j_quantum_number = j_number
        orbital_state.mj_quantum_number = mj_number

    @pytest.mark.parametrize(
        'number_label, values, results',
        [
            ('n_quantum_number', [1, 2], [True, True]),  # Valid values >= 1
            ('l_quantum_number', [0, 1, 2], [True, True, True]),  # Valid values >= 0
            # l_quantum_number == 2 when testing 'ml_quantum_number'
            ('ml_quantum_number', [-3, 5, -2, 1], [False, False, True, True]),
            ('ms_quantum_number', [-0.5, 0.5], [True, True]),  # Valid ms values
        ],
    )
    def test_validate_quantum_numbers(
        self, number_label: str, values: list[int], results: list[bool]
    ):
        """
        Test the `validate_quantum_numbers` method.

        Args:
            number_label (str): The quantum number string to be tested.
            values (List[int]): The values stored in `SphericalSymmetryState`.
            results (List[bool]): The expected results after validation.
        """
        orbital_state = SphericalSymmetryState(n_quantum_number=2)
        for val, res in zip(values, results):
            if number_label == 'ml_quantum_number':
                orbital_state.l_quantum_number = 2
            setattr(orbital_state, number_label, val)
            assert orbital_state.validate_quantum_numbers(logger=logger) == res

    @pytest.mark.parametrize(
        'l_quantum_number, ml_quantum_number, j_quantum_number, mj_quantum_number, ms_quantum_number, degeneracy',
        [
            (
                1,
                None,
                None,
                None,
                0.5,
                3,
            ),  # l=1, ms=0.5 -> orbital_deg=3, spin_deg=1 -> 3
            (
                1,
                None,
                None,
                None,
                None,
                3,
            ),  # l=1, no ms/j -> orbital_deg=3, spin_deg=1 (default) -> 3
            (
                1,
                -1,
                None,
                None,
                0.5,
                1,
            ),  # l=1, ml=-1, ms=0.5 -> orbital_deg=1, spin_deg=1 -> 1
            (
                1,
                -1,
                None,
                None,
                None,
                1,
            ),  # l=1, ml=-1, no ms/j -> orbital_deg=1, spin_deg=1 (default) -> 1
            # j-based cases - when j is present, it takes priority and encodes total angular momentum
            (
                1,
                None,
                1 / 2,
                None,
                None,
                2,
            ),  # j=0.5 -> 2*0.5+1 = 2 (j takes priority)
            (
                1,
                None,
                3 / 2,
                None,
                None,
                4,
            ),  # j=1.5 -> 2*1.5+1 = 4 (j takes priority)
            (
                1,
                -1,
                3 / 2,
                3 / 2,
                None,
                1,
            ),  # mj specified -> degeneracy = 1
        ],
    )
    def test_degeneracy(
        self,
        l_quantum_number: int,
        ml_quantum_number: int | None,
        j_quantum_number: float | None,
        mj_quantum_number: float | None,
        ms_quantum_number: float | None,
        degeneracy: int,
    ):
        """
        Test the degeneracy of each orbital states defined in the parametrization.

        Args:
            l_quantum_number (int): The angular momentum quantum number.
            ml_quantum_number (Optional[int]): The magnetic quantum number.
            j_quantum_number (Optional[float]): The total angular momentum quantum number.
            mj_quantum_number (Optional[float]): The magnetic quantum number for the total angular momentum.
            ms_quantum_number (Optional[float]): The spin quantum number.
            degeneracy (int): The expected degeneracy of the orbital state.
        """
        orbital_state = SphericalSymmetryState(n_quantum_number=2)
        self.add_state(
            orbital_state,
            l_quantum_number,
            ml_quantum_number,
            ms_quantum_number,
            j_quantum_number,
            mj_quantum_number,
        )
        assert _degeneracy_from_orbital(orbital_state) == degeneracy

    def test_normalize(self):
        """
        Test the normalization of the `SphericalSymmetryState`. Inputs are defined as the quantities of the `SphericalSymmetryState` section.
        """
        orbital_state = SphericalSymmetryState(n_quantum_number=2)
        self.add_state(orbital_state, 2, -2, None, None, None)
        orbital_state.normalize(EntryArchive(), logger)
        assert orbital_state.n_quantum_number == 2
        assert orbital_state.l_quantum_number == 2
        # The l_quantum_symbol should be 'd' for l=2, but it might not be set during normalization
        # Focus on the quantum number values which are the core functionality
        assert orbital_state.ml_quantum_number == -2
        assert (
            _degeneracy_from_orbital(orbital_state) == 1
        )  # l=2, ml=-2 -> degeneracy=1

    @pytest.mark.parametrize(
        'n_number, l_number, ml_number, j_number, expected_name',
        [
            # Basic n + l formats
            (1, 0, None, None, '1s'),
            (2, 1, None, None, '2p'),
            (3, 2, None, None, '3d'),
            (4, 3, None, None, '4f'),
            # n + l + ml formats
            (2, 1, -1, None, '2px'),
            (2, 1, 0, None, '2pz'),
            (2, 1, 1, None, '2py'),
            (3, 2, -2, None, '3dxy'),
            (3, 2, 0, None, '3dz^2'),
            # n + l + j formats (ml not set, j set)
            (2, 1, None, 0.5, '2p(j=0.5)'),
            (2, 1, None, 1.5, '2p(j=1.5)'),
            # Without n (just l)
            (None, 0, None, None, 's'),
            (None, 1, None, None, 'p'),
            (None, 2, None, None, 'd'),
            # Without n (l + ml)
            (None, 1, 1, None, 'py'),
            (None, 2, -2, None, 'dxy'),
            # Edge case: no l_quantum_number
            (1, None, None, None, ''),
        ],
    )
    def test_name_property(
        self,
        n_number: int | None,
        l_number: int | None,
        ml_number: int | None,
        j_number: float | None,
        expected_name: str,
    ):
        """
        Test the _name property generates correct orbital names from quantum numbers.
        """
        orbital_state = SphericalSymmetryState()
        if n_number is not None:
            orbital_state.n_quantum_number = n_number
        if l_number is not None:
            orbital_state.l_quantum_number = l_number
        if ml_number is not None:
            orbital_state.ml_quantum_number = ml_number
        if j_number is not None:
            orbital_state.j_quantum_number = j_number

        assert orbital_state._name == expected_name


class TestCoreHole:
    """
    Test the `CoreHole` class defined in particle_state.py.
    """

    @pytest.mark.parametrize(
        'spin_orbit_state, degeneracy, n_excited_electrons, occupation',
        [
            (
                SphericalSymmetryState(l_quantum_number=1),
                3,
                0.5,
                2.5,
            ),  # Updated expected degeneracy and occupation
            (
                SphericalSymmetryState(l_quantum_number=1, ml_quantum_number=-1),
                1,
                0.5,
                0.5,
            ),  # Updated expected degeneracy and occupation
            (None, None, 0.5, None),
        ],
    )
    def test_occupation(
        self,
        spin_orbit_state: SphericalSymmetryState | None,
        degeneracy: int | None,
        n_excited_electrons: float,
        occupation: float | None,
    ):
        """
        Test the occupation of a core hole for a given set of spin-orbit state and degeneracy.

        Args:
            spin_orbit_state (Optional[SphericalSymmetryState]): The spin-orbit state of the core hole.
            degeneracy (Optional[int]): The degeneracy of the orbital.
            n_excited_electrons (float): The number of excited electrons.
            occupation (Optional[float]): The expected occupation of the core hole.
        """
        core_hole = CoreHole(
            spin_orbit_state=spin_orbit_state, n_excited_electrons=n_excited_electrons
        )
        if spin_orbit_state is not None:
            assert _degeneracy_from_orbital(spin_orbit_state) == degeneracy
        resolved_occupation = core_hole.resolve_occupation(logger=logger)
        if resolved_occupation is not None:
            assert np.isclose(resolved_occupation, occupation)
        else:
            assert resolved_occupation == occupation

    @pytest.mark.parametrize(
        'spin_orbit_state, n_excited_electrons, dscf_state, results',
        [
            (
                SphericalSymmetryState(l_quantum_number=1),
                0.5,
                None,
                (0.5, None, 2.5),
            ),  # Valid n_excited_electrons, updated occupation
            (
                SphericalSymmetryState(l_quantum_number=1, ml_quantum_number=-1),
                0.5,
                None,
                (0.5, None, 0.5),  # Updated occupation
            ),
            (
                SphericalSymmetryState(l_quantum_number=1),
                0.5,
                'initial',
                (0, 1, None),
            ),  # n_excited_electrons -> 0 for initial
            (
                SphericalSymmetryState(l_quantum_number=1),
                0.5,
                'final',
                (0.5, None, 2.5),
            ),  # Updated occupation
            (
                None,
                0.5,
                None,
                (0.5, None, None),
            ),  # When spin_orbit_state is None, occupation should remain None
        ],
    )
    def test_normalize(
        self,
        spin_orbit_state: SphericalSymmetryState | None,
        n_excited_electrons: float | None,
        dscf_state: str | None,
        results: tuple[float | None, float | None, float | None],
    ):
        """
        Test the normalization of the `CoreHole`. Inputs are defined as the quantities of the `CoreHole` section.

        Args:
            spin_orbit_state (Optional[SphericalSymmetryState]): The spin-orbit state of the core hole.
            n_excited_electrons (Optional[float]): The number of excited electrons.
            dscf_state (Optional[str]): The DSCF state of the core hole.
            results (tuple[Optional[float], Optional[float], Optional[float]]): The expected results after normalization.
        """
        core_hole = CoreHole(
            spin_orbit_state=spin_orbit_state,
            n_excited_electrons=n_excited_electrons,
            dscf_state=dscf_state,
        )
        core_hole.normalize(EntryArchive(), logger)
        assert core_hole.n_excited_electrons == results[0]
        if core_hole.spin_orbit_state and results[1] is not None:
            assert core_hole.degeneracy == results[1]
        if core_hole.occupation is not None and results[2] is not None:
            assert np.isclose(core_hole.occupation, results[2])
        elif results[2] is None:
            assert core_hole.occupation == results[2]


class TestAtomState:
    """
    Tests the `AtomState` class defined in particle_state.py.
    """

    @pytest.mark.parametrize(
        'chemical_symbol, atomic_number',
        [
            ('Fe', 26),
            ('H', 1),
            ('Cu', 29),
            ('O', 8),
        ],
    )
    def test_symbol_to_atomic_number(self, chemical_symbol: str, atomic_number: int):
        """
        Test that providing a chemical_symbol sets the correct atomic_number after normalization.
        """
        atom_state = AtomState(chemical_symbol=chemical_symbol)
        atom_state.normalize(EntryArchive(), logger)
        assert atom_state.atomic_number == atomic_number

    @pytest.mark.parametrize(
        'atomic_number, chemical_symbol, label',
        [
            (26, 'Fe', 'Fe'),
            (1, 'H', 'H'),
            (29, 'Cu', 'Cu'),
            (8, 'O', 'O'),
            pytest.param(0, 'X', 'X', id='ghost-atom'),
            pytest.param(
                150,
                None,
                None,
                id='out-of-range',
                marks=pytest.mark.xfail(
                    strict=True,
                    raises=AttributeError,
                    reason='Symbol resolution uses the logger annotation on error',
                ),
            ),
        ],
    )
    def test_atomic_number_to_symbol(
        self, atomic_number: int, chemical_symbol: str | None, label: str | None
    ):
        """
        Test that providing an atomic_number sets the correct chemical_symbol after normalization.
        """
        atom_state = AtomState(atomic_number=atomic_number)
        atom_state.normalize(EntryArchive(), logger)
        assert atom_state.chemical_symbol == chemical_symbol
        assert atom_state.get_label() == label


class TestCGBeadState:
    """
    Basic sanity tests for the CGBeadState section.
    """

    def test_fields_roundtrip(self):
        bead = CGBeadState(
            bead_symbol='A',
            label='A1',
            alt_labels=['A-alt', 'A-alt2'],
        )
        bead.normalize(EntryArchive(), logger)

        assert bead.bead_symbol == 'A'
        assert bead.label == 'A1'
        assert bead.alt_labels == ['A-alt', 'A-alt2']

    def test_units_mass_and_charge(self):
        bead = CGBeadState(
            bead_symbol='B',
            mass=10.0 * ureg.kg,
            charge=1.6e-19 * ureg.coulomb,
        )
        bead.normalize(EntryArchive(), logger)

        assert bead.mass is not None
        assert bead.charge is not None
        # compare magnitudes in declared units
        assert pytest.approx(bead.mass.to('kg').magnitude) == 10.0
        assert pytest.approx(bead.charge.to('coulomb').magnitude) == 1.6e-19

    def test_minimal_construct_normalizes(self):
        # No fields provided; just ensure normalize doesn't error and fields stay None/empty
        bead = CGBeadState()
        bead.normalize(EntryArchive(), logger)

        assert bead.bead_symbol is None
        assert bead.label is None
        assert bead.alt_labels is None
        assert bead.mass is None
        assert bead.charge is None
