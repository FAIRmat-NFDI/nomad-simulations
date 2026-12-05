from nomad_simulations.schema_packages.particle_state import AtomState

model_system = ModelSystem()
for symbol in ['Si', 'Si']:
    atom = AtomState(chemical_symbol=symbol)
    model_system.particle_states.append(atom)
