import pytest
import structlog
from nomad.utils import get_logger

from nomad_simulations.schema_packages.model_system import (
    Symmetry,
    SystemDefinition,
)
from nomad_simulations.schema_packages.particle_state import AtomState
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


def test_get_sibling_section_result_idempotent_and_no_mutation():
    parent = SystemDefinition()
    c0 = AtomState(chemical_symbol='H')
    c1 = AtomState(chemical_symbol='O')
    parent.particle_states.extend([c0, c1])
    s = Symmetry()
    parent.representative_symmetry = s

    # First call
    got0 = get_sibling_section(s, 'particle_states', logger, index_sibling=0)
    got1 = get_sibling_section(s, 'particle_states', logger, index_sibling=1)

    assert got0 is c0
    assert got1 is c1

    # Second call (idempotent return values; we purposefully do NOT assert on logs)
    got0_bis = get_sibling_section(s, 'particle_states', logger, index_sibling=0)
    got1_bis = get_sibling_section(s, 'particle_states', logger, index_sibling=1)

    assert got0_bis is c0
    assert got1_bis is c1

    # Structure was not mutated by calls
    assert parent.particle_states == [c0, c1]
    assert parent.representative_symmetry == s


@pytest.mark.parametrize(
    'sibling_section_name, index_sibling, expected',
    [
        pytest.param('', 0, None, id='empty-name'),
        pytest.param('particle_states', 5, None, id='index-out-of-bounds'),
    ],
)
def test_get_sibling_section_edge_cases_stable(
    sibling_section_name, index_sibling, expected
):
    parent = SystemDefinition()
    particle_state = AtomState(chemical_symbol='H')
    symm = Symmetry()
    parent.particle_states.append(particle_state)
    parent.representative_symmetry = symm

    # Call twice; both should yield the same (None here)
    out1 = get_sibling_section(
        symm, sibling_section_name, logger, index_sibling=index_sibling
    )
    out2 = get_sibling_section(
        symm, sibling_section_name, logger, index_sibling=index_sibling
    )

    assert out1 is expected
    assert out2 is expected

    # No mutation of structure
    assert parent.particle_states == [particle_state]
    assert parent.representative_symmetry == symm


def test_get_sibling_section_uses_cache():
    """Test that get_sibling_section caches results to avoid repeated XPath lookups."""
    parent = SystemDefinition()
    c0 = AtomState(chemical_symbol='H')
    c1 = AtomState(chemical_symbol='O')
    parent.particle_states.extend([c0, c1])
    s = Symmetry()
    parent.representative_symmetry = s

    # Verify cache is initially empty
    assert '_sibling_particle_states_0' not in s.m_cache
    assert '_sibling_particle_states_1' not in s.m_cache

    # First call - should populate cache
    got0 = get_sibling_section(s, 'particle_states', logger, index_sibling=0)
    assert got0 is c0
    assert '_sibling_particle_states_0' in s.m_cache
    assert s.m_cache['_sibling_particle_states_0'] is c0

    # Second call - should use cache
    got0_cached = get_sibling_section(s, 'particle_states', logger, index_sibling=0)
    assert got0_cached is c0
    assert got0_cached is s.m_cache['_sibling_particle_states_0']

    # Different index - should create separate cache entry
    got1 = get_sibling_section(s, 'particle_states', logger, index_sibling=1)
    assert got1 is c1
    assert '_sibling_particle_states_1' in s.m_cache
    assert s.m_cache['_sibling_particle_states_1'] is c1


def test_get_sibling_section_caches_none_results():
    """Test that None results (failed lookups) are also cached to avoid repeated failures."""
    parent = SystemDefinition()
    particle_state = AtomState(chemical_symbol='H')
    parent.particle_states.append(particle_state)
    s = Symmetry()
    parent.representative_symmetry = s

    # Out of bounds lookup - should cache None
    cache_key = '_sibling_particle_states_5'
    assert cache_key not in s.m_cache

    result1 = get_sibling_section(s, 'particle_states', logger, index_sibling=5)
    assert result1 is None
    assert cache_key in s.m_cache
    assert s.m_cache[cache_key] is None

    # Second call - should return cached None
    result2 = get_sibling_section(s, 'particle_states', logger, index_sibling=5)
    assert result2 is None
    assert result2 is s.m_cache[cache_key]


def test_get_sibling_section_cache_key_uniqueness():
    """Test that cache keys are unique per sibling name and index."""
    parent = SystemDefinition()
    particle_state = AtomState(chemical_symbol='H')
    parent.particle_states.append(particle_state)
    s = Symmetry()
    parent.representative_symmetry = s

    # Cache different siblings
    get_sibling_section(s, 'particle_states', logger, index_sibling=0)
    get_sibling_section(s, 'cell', logger, index_sibling=0)

    # Should have separate cache entries
    assert '_sibling_particle_states_0' in s.m_cache
    assert '_sibling_cell_0' in s.m_cache
    assert s.m_cache['_sibling_particle_states_0'] is not None
    # cell might be None but key should exist


# ! Missing test for RusselSandersState (but this class will probably be deprecated)
