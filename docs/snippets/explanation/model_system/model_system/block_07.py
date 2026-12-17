from nomad_simulations.schema_packages.model_system import SystemDefinition
from nomad_simulations.schema_packages.particle_state import AtomState

# Root system definition of an interface between materials A and B
interface = SystemDefinition()
for symbol in material_A_symbols + material_B_symbols:
    interface.particle_states.append(AtomState(chemical_symbol=symbol))

n_A, n_B = len(material_A_symbols), len(material_B_symbols)

# Each material as a subsystem, selected by particle indices
material_A = SystemDefinition(
    name='Material A', branch_label='region', particle_indices=list(range(n_A))
)
material_B = SystemDefinition(
    name='Material B',
    branch_label='region',
    particle_indices=list(range(n_A, n_A + n_B)),
)
interface.sub_systems.extend([material_A, material_B])

# Positions and cell are stored in configurations referencing `interface`
