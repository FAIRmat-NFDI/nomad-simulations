import numpy as np
from nomad.units import ureg

from nomad_simulations.schema_packages.model_system import (
    Configuration,
    ModelSystem,
    SystemDefinition,
)
from nomad_simulations.schema_packages.particle_state import AtomState


def minimal_model_system_example() -> ModelSystem:
    """Create a minimal ModelSystem with one system definition and one configuration."""
    definition = SystemDefinition(periodic_boundary_conditions=[True, True, True])
    for symbol in ['Si', 'Si']:
        definition.particle_states.append(AtomState(chemical_symbol=symbol))

    configuration = Configuration(
        system_definition=definition,
        lattice_vectors=np.eye(3) * 5.43 * ureg.angstrom,
        positions=np.array([[0.0, 0.0, 0.0], [1.3575, 1.3575, 1.3575]]) * ureg.angstrom,
    )

    model_system = ModelSystem(
        system_definitions=[definition],
        configurations=[configuration],
    )
    # The parser states which configuration represents the definition and the entry
    definition.representative_configuration = configuration
    model_system.representative_configuration = configuration

    return model_system
