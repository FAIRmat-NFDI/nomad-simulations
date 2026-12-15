import numpy as np
from nomad.units import ureg

from nomad_simulations.schema_packages.model_system import (
    Configuration,
    ModelSystem,
    SystemDefinition,
)
from nomad_simulations.schema_packages.particle_state import AtomState

# Identity: two silicon atoms, periodic in all directions
definition = SystemDefinition(
    n_particles=2, periodic_boundary_conditions=[True, True, True]
)
for _ in range(2):
    definition.particle_states.append(AtomState(chemical_symbol='Si'))

# Structure: one configuration with cell and positions
configuration = Configuration(
    lattice_vectors=np.array(
        [[0.0, 2.715, 2.715], [2.715, 0.0, 2.715], [2.715, 2.715, 0.0]]
    )
    * ureg.angstrom,
    positions=np.array([[0.0, 0.0, 0.0], [1.3575, 1.3575, 1.3575]]) * ureg.angstrom,
)

# Container and the links, all stated by the producer
silicon = ModelSystem()
silicon.system_definitions.append(definition)
silicon.configurations.append(configuration)
configuration.system_definition = definition
definition.representative_configuration = configuration
silicon.representative_configuration = configuration

# `ModelSystem.from_ase_atoms(atoms)` builds the same three linked sections.
# After the entry is normalized:
#   definition.type                                      -> 'bulk'
#   definition.representative_symmetry.space_group_symbol -> 'Fd-3m'
#   definition.chemical_formula.reduced                  -> 'Si'
