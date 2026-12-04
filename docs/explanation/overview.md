# Schema Explanation

This section contains hand-written guidance for understanding the existing schema.
It complements the generated `Schema Navigation` reference and focuses on
concepts, rationale, traversal, and usage of current schema components.

## [Simulation Entry](simulation_entry.md)

Guidance for how `Simulation`, `BaseSimulation`, and `Program` are structured and used in the NOMAD archive.

## [Model System](model_system/overview.md)

Conceptual guidance for modeling system structure and ownership.

- [Representation Architecture](model_system/representation.md)
- [Electronic States](model_system/electronic_states.md)

## Model Method

- [Model Method Overview](model_method/overview.md): explanation of how method information is organized in the existing hierarchy.
- [Basis Sets](model_method/basis_sets.md): domain-specific explanation of basis set families and modeling conventions.

## [Outputs](outputs/overview.md)

How calculated observations relate to saved structures, source coordinates and
SCF iterations.

## [Workflow](workflow/overview.md)

How task links, ordering and workflow-level results organize observations.
