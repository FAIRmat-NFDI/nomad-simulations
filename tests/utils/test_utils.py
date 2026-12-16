from dataclasses import dataclass

import pytest
import structlog
from nomad.datamodel.data import ArchiveSection
from nomad.utils import get_logger

from nomad_simulations.schema_packages.model_system import (
    Symmetry,
    SystemDefinition,
)
from nomad_simulations.schema_packages.outputs import Outputs
from nomad_simulations.schema_packages.particle_state import AtomState
from nomad_simulations.schema_packages.properties import (
    ElectronicDensityOfStates,
    ElectronicEigenvalues,
)
from nomad_simulations.schema_packages.utils import get_sibling_section, log

from . import logger

LOGGER = get_logger('TestLogger')


def f_kernel(f, a):
    logger = f.__annotations__['logger']
    logger.info('Executing func.')
    return int(a)


@log(logger=LOGGER)
def example_func1(a):
    return f_kernel(example_func1, a)


@log
def example_func2(a):
    return f_kernel(example_func2, a)


@pytest.mark.skipif(not structlog.is_configured(), reason='Cannot use struclog.')
@pytest.mark.parametrize(
    'func, logger_kwarg, logger_name',
    [
        pytest.param(example_func1, None, 'TestLogger', id='defined'),
        pytest.param(
            example_func2, get_logger('TestLogger2'), 'TestLogger2', id='as_kwarg'
        ),
        pytest.param(
            example_func2,
            None,
            'nomad_simulations.schema_packages.utils.utils',
            id='default',
        ),
    ],
)
def test_log(func, logger_kwarg, logger_name, log_output):
    """
    Test for the `log` decorator.
    """

    logger = logger_kwarg if logger_kwarg is not None else LOGGER
    if logger_kwarg:
        func('a', logger=logger)
    else:
        func('a')

    flogger = func.__annotations__['logger']
    assert (
        flogger.logger.name
        if hasattr(flogger, 'logger')
        else flogger.name == logger_name
    )

    assert 'Executing func' in log_output.entries[0].get('event')
    assert (
        f'Exception raised in {func.__name__}: invalid literal for int'
        in log_output.entries[1].get('event')
    )


@dataclass
class SiblingLayout:
    """
    A parent section holding the section a lookup starts from and a repeating sibling
    subsection. The tests of `get_sibling_section` only use these fields, so the carrier
    can be swapped by editing its builder.
    """

    parent: ArchiveSection
    section: ArchiveSection  # where the lookup starts
    sibling_name: str  # repeating subsection of the parent
    siblings: list  # its entries, in order
    cache_keys: list[str]  # expected cache keys for the indices 0 and 1
    out_of_range_key: str  # expected cache key for the index 5
    missing_name: str  # a name the parent has no subsection for
    missing_key: str  # expected cache key for `missing_name` at the index 0


def _system_definition_layout() -> SiblingLayout:
    parent = SystemDefinition()
    siblings = [AtomState(chemical_symbol='H'), AtomState(chemical_symbol='O')]
    parent.particle_states.extend(siblings)
    section = Symmetry()
    parent.representative_symmetry = section
    return SiblingLayout(
        parent=parent,
        section=section,
        sibling_name='particle_states',
        siblings=siblings,
        cache_keys=[
            '_related_m_parent.particle_states_0',
            '_related_m_parent.particle_states_1',
        ],
        out_of_range_key='_related_m_parent.particle_states_5',
        missing_name='cell',
        missing_key='_related_m_parent.cell_0',
    )


def _outputs_layout() -> SiblingLayout:
    """The layout in which `ElectronicDensityOfStates` uses the lookup."""
    parent = Outputs()
    siblings = [ElectronicEigenvalues(), ElectronicEigenvalues()]
    parent.electronic_eigenvalues.extend(siblings)
    section = ElectronicDensityOfStates()
    parent.electronic_dos.append(section)
    return SiblingLayout(
        parent=parent,
        section=section,
        sibling_name='electronic_eigenvalues',
        siblings=siblings,
        cache_keys=[
            '_related_m_parent.electronic_eigenvalues_0',
            '_related_m_parent.electronic_eigenvalues_1',
        ],
        out_of_range_key='_related_m_parent.electronic_eigenvalues_5',
        missing_name='cell',
        missing_key='_related_m_parent.cell_0',
    )


@pytest.fixture(
    params=[
        pytest.param(_system_definition_layout, id='system-definition'),
        pytest.param(_outputs_layout, id='outputs'),
    ]
)
def sibling_layout(request) -> SiblingLayout:
    return request.param()


def assert_layout_unchanged(layout: SiblingLayout) -> None:
    assert list(getattr(layout.parent, layout.sibling_name)) == layout.siblings
    assert layout.section.m_parent is layout.parent


def test_get_sibling_section_result_idempotent_and_no_mutation(sibling_layout):
    layout = sibling_layout
    for _ in range(2):  # the second round must return the same objects
        for index, expected in enumerate(layout.siblings):
            got = get_sibling_section(
                layout.section, layout.sibling_name, logger, index_sibling=index
            )
            assert got is expected
    assert_layout_unchanged(layout)


@pytest.mark.parametrize(
    'use_sibling_name, index_sibling',
    [
        pytest.param(False, 0, id='empty-name'),
        pytest.param(True, 5, id='index-out-of-bounds'),
    ],
)
def test_get_sibling_section_edge_cases_stable(
    sibling_layout, use_sibling_name, index_sibling
):
    layout = sibling_layout
    name = layout.sibling_name if use_sibling_name else ''
    for _ in range(2):
        assert (
            get_sibling_section(
                layout.section, name, logger, index_sibling=index_sibling
            )
            is None
        )
    assert_layout_unchanged(layout)


def test_get_sibling_section_uses_cache(sibling_layout):
    """Test that get_sibling_section caches results to avoid repeated XPath lookups."""
    layout = sibling_layout
    cache = layout.section.m_cache
    assert not any(key in cache for key in layout.cache_keys)

    # First call populates the cache, the second returns the cached object
    got0 = get_sibling_section(layout.section, layout.sibling_name, logger)
    assert got0 is layout.siblings[0]
    assert cache[layout.cache_keys[0]] is layout.siblings[0]
    got0_cached = get_sibling_section(layout.section, layout.sibling_name, logger)
    assert got0_cached is cache[layout.cache_keys[0]]

    # A different index gets its own entry
    got1 = get_sibling_section(
        layout.section, layout.sibling_name, logger, index_sibling=1
    )
    assert got1 is layout.siblings[1]
    assert cache[layout.cache_keys[1]] is layout.siblings[1]


def test_get_sibling_section_caches_none_results(sibling_layout):
    """Test that None results (failed lookups) are also cached to avoid repeated failures."""
    layout = sibling_layout
    cache = layout.section.m_cache
    assert layout.out_of_range_key not in cache

    result1 = get_sibling_section(
        layout.section, layout.sibling_name, logger, index_sibling=5
    )
    assert result1 is None
    assert layout.out_of_range_key in cache
    assert cache[layout.out_of_range_key] is None

    result2 = get_sibling_section(
        layout.section, layout.sibling_name, logger, index_sibling=5
    )
    assert result2 is None


def test_get_sibling_section_cache_key_uniqueness(sibling_layout):
    """Test that cache keys are unique per sibling name and index."""
    layout = sibling_layout
    get_sibling_section(layout.section, layout.sibling_name, logger)
    get_sibling_section(layout.section, layout.missing_name, logger)

    cache = layout.section.m_cache
    assert cache[layout.cache_keys[0]] is layout.siblings[0]
    assert layout.missing_key in cache  # holds None: the parent has no such section


# ! Missing test for RusselSandersState (but this class will probably be deprecated)
