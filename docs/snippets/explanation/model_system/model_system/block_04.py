from nomad_simulations.schema_packages.model_system import SystemDefinition

# Root system definition of a bulk with an active site
bulk = SystemDefinition()  # particle_states, periodic_boundary_conditions, ...

# Define the active site as a subsystem
active_site = SystemDefinition(
    type='active_atom',
    particle_indices=[0, 5, 12],  # indices into the root particle order
)
bulk.sub_systems.append(active_site)

# The positions of the active site in one configuration
for configuration in model_system.configurations:
    if configuration.system_definition is bulk:
        site_positions = configuration.positions[active_site.particle_indices]
