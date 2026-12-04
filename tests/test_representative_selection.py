"""Representative selection, promotion and identity diagnostics."""

import numpy as np
import pytest
from ase.build import bulk
from nomad.datamodel import EntryArchive, EntryMetadata
from nomad.normalizing.metainfo import MetainfoNormalizer
from nomad.units import ureg
from nomad.utils import get_logger

from nomad_simulations.schema_packages.atoms_state import AtomsState
from nomad_simulations.schema_packages.general import Simulation
from nomad_simulations.schema_packages.model_method import ModelMethod
from nomad_simulations.schema_packages.model_system import ModelSystem
from nomad_simulations.schema_packages.numerical_settings import KMesh, KSpace


@pytest.fixture
def logger():
    return get_logger(__name__)


@pytest.mark.parametrize(
    'symbols,selected,count,expected_formula',
    [
        ([['He']], None, 1, 'He'),
        ([['He'], None], None, 1, None),
        ([None, ['He']], 1, 1, 'He'),
        ([None, None], None, 1, None),
        ([['He'], None], None, 2, None),
    ],
)
def test_representative_identity_availability(
    symbols, selected, count, expected_formula, logger
):
    """Diagnose missing representative identity without copying other frames."""
    systems = [
        ModelSystem(
            positions=[[0, 0, 0]] * (count if i == len(symbols) - 1 else 1),
            particle_states=[
                AtomsState(chemical_symbol=symbol) for symbol in values or []
            ],
            is_representative=i == selected,
        )
        for i, values in enumerate(symbols)
    ]
    archive = EntryArchive(
        metadata=EntryMetadata(), data=Simulation(model_system=systems)
    )
    MetainfoNormalizer().normalize(archive, logger)
    representative = systems[archive.data.representative_system_index]
    formula = representative.chemical_formula
    assert (formula.hill if formula else None) == expected_formula
    assert [len(system.particle_states) for system in systems] == [
        len(s or []) for s in symbols
    ]


def test_promotion_signal_parent_fallback_and_repeated_analysis(logger, monkeypatch):
    system = ModelSystem(
        positions=[[0, 0, 0]], particle_states=[AtomsState(chemical_symbol='He')]
    )
    simulation = Simulation(model_system=[system])
    archive = EntryArchive(data=simulation)
    calls = []
    original = ModelSystem.normalize

    def normalize(self, archive, logger):
        calls.append(self)
        return original(self, archive, logger)

    monkeypatch.setattr(ModelSystem, 'normalize', normalize)
    simulation.normalize(archive, logger)
    simulation.normalize(archive, logger)
    assert calls == [system]
    assert system.chemical_formula.hill == 'He'
    assert simulation._validate_and_set_representative_system(logger=logger) is False


def test_early_selection_prepares_a_numerical_consumer_in_one_pass(logger):
    system = ModelSystem.from_ase_atoms(bulk('Si', 'diamond', a=5.43), logger=logger)
    system.is_representative = False
    mesh = KMesh(grid=[2, 2, 2])
    settings = KSpace(k_mesh=[mesh])
    archive = EntryArchive(
        metadata=EntryMetadata(),
        data=Simulation(
            model_system=[system],
            model_method=[ModelMethod(numerical_settings=[settings])],
        ),
    )
    MetainfoNormalizer().normalize(archive, logger)
    assert system.chemical_formula.hill == 'Si2'
    assert settings.reciprocal_lattice_vectors is not None
    assert mesh.k_line_density is not None


def test_multiple_flags_use_last_flag_even_with_a_supplied_index(logger):
    simulation = Simulation(
        model_system=[
            ModelSystem(is_representative=True),
            ModelSystem(is_representative=True),
        ],
        representative_system_index=0,
    )
    assert simulation._validate_and_set_representative_system(logger=logger) is False
    assert simulation.representative_system_index == 1
    assert not simulation.model_system[0].is_representative


def test_explicit_nonfinal_index_reports_promotion_once(logger):
    simulation = Simulation(
        model_system=[ModelSystem(), ModelSystem()], representative_system_index=0
    )
    assert simulation._validate_and_set_representative_system(logger=logger) is True
    assert simulation.representative_system_index == 0
    assert simulation._validate_and_set_representative_system(logger=logger) is False


def atomic_system(representative=False):
    return ModelSystem(
        is_representative=representative,
        positions=[[0, 0, 0]] * ureg.angstrom,
        lattice_vectors=np.eye(3) * 10 * ureg.angstrom,
        periodic_boundary_conditions=[False, False, False],
        particle_states=[AtomsState(chemical_symbol='He')],
    )


def test_default_representative_is_analyzed_in_first_normalization_pass(logger):
    archive = EntryArchive(
        metadata=EntryMetadata(), data=Simulation(model_system=[atomic_system()])
    )
    MetainfoNormalizer().normalize(archive, logger)
    assert archive.data.representative_system_index == 0
    assert archive.data.model_system[0].chemical_formula.hill == 'He'


def test_schema_honors_nonfinal_representative_and_reports_missing_hierarchy(
    logger, caplog
):
    selected, other = atomic_system(True), atomic_system()
    other.sub_systems = [ModelSystem(name='group', particle_indices=[0])]
    archive = EntryArchive(
        metadata=EntryMetadata(), data=Simulation(model_system=[selected, other])
    )
    MetainfoNormalizer().normalize(archive, logger)
    assert archive.data.representative_system_index == 0
    assert selected.is_representative and not other.is_representative
    assert not selected.sub_systems
    assert 'missing a hierarchy' in caplog.text


def test_missing_identity_is_diagnosed_without_schema_relocation(logger, caplog):
    source, representative = (
        atomic_system(),
        ModelSystem(is_representative=True, positions=[[1, 0, 0]] * ureg.angstrom),
    )
    archive = EntryArchive(
        metadata=EntryMetadata(), data=Simulation(model_system=[source, representative])
    )
    MetainfoNormalizer().normalize(archive, logger)
    assert source.particle_states and not representative.particle_states
    assert 'missing particle identity' in caplog.text
