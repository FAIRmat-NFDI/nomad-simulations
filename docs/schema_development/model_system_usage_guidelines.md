# Model System Schema Usage Guidelines

## Required Rules

1. State every link.
Do: set `Configuration.system_definition` on every configuration, `SystemDefinition.representative_configuration` on every root system definition with a structure (a subsystem shares the configurations of its root), and `ModelSystem.representative_configuration` once per entry, also when there is a single configuration. A mapping parser that cannot write a reference may state these links as indices instead (`Configuration.system_definition_index`, `SystemDefinition.representative_configuration_index`, `ModelSystem.representative_configuration_index`), which the parser resolves into the references before normalization; a negative index counts from the end, and an index still set at normalization is reported and unset.
Do not: rely on the schema to pick a first or last section; an unset link means not parsed and not inferable, and the properties that depend on it stay unset.
Reference: [Model System](../explanation/model_system/overview.md), [Normalization](normalize.md)

2. Keep identity, geometry and decomposition separate.
Do: put particle identity, periodic boundary conditions and the subsystem tree on the `SystemDefinition` (`sub_systems` for physical decomposition, `SystemDefinition -> SubSystemEdge -> SystemDefinition`).
Do: put positions, velocities and the cell of each stored structure on a `Configuration`.
Do not: repeat a system definition per configuration when the identity of the particles does not change.
Reference: [Model System](../explanation/model_system/overview.md)

3. Keep parser-native geometry on the configuration.
Do: store the parsed positions and `lattice_vectors` directly on the `Configuration`.
Do not: overwrite parser-native geometry during normalization.
Reference: [Normalization](normalize.md)

4. Reuse structure by reference instead of duplication.
Do: define structural descriptors once, in the system definition or configuration they belong to.
Do: reference those sections from methods/outputs where possible.
Do not: duplicate equivalent structural data across branches.
Reference: [Model System](../explanation/model_system/overview.md)

5. Use normalization for completion and validation.
Do: derive missing descriptors and run consistency checks.
Do not: silently rewrite explicit parser intent.
Reference: [Normalization](normalize.md)

6. Keep documentation invariants synchronized.
Do: update affected explanation pages in the same PR when usage rules change.
Do: keep this page as policy-only and move long examples elsewhere.
Reference: [Model System](../explanation/model_system/overview.md), [Documentation Writing Guide](../contributor_guides/documentation_writing_guide.md)

!!! info "Contributor Note"
    This page defines required usage rules for `ModelSystem` and should stay
    concise. Keep long implementation details and extended examples in linked
    pages.
