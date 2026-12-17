from nomad_simulations.schema_packages.model_system import SystemDefinition
from nomad_simulations.schema_packages.particle_state import AtomState

definition = SystemDefinition(n_particles=2)
for symbol in ['Si', 'Si']:
    definition.particle_states.append(AtomState(chemical_symbol=symbol))
