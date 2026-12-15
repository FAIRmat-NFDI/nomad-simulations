# `ModelSystem`

## Pages in This Section

- [Representation Architecture](representation.md)
- [Electronic States](electronic_states.md)

## Schema Navigation References

- [Model System](../../schema/model_system.md)
- [Alternative Representations](../../schema/representations.md)
- [Chemical Formula](../../schema/chemical_formula.md)
- [Particle States](../../schema/particle_states.md)
- [Symmetry](../../schema/symmetry.md)

## Overview

The `ModelSystem` of a simulation holds the structures of the simulated system. It separates what a simulation keeps fixed, or changes rarely, from what changes at every step. The *system definitions* describe the identity of the particles: their states, their grouping into subsystems, bonds, charge and spin, and the periodic boundary conditions. The *configurations* describe one stored structure each, typically a frame of a trajectory or a step of an optimization: positions, velocities and the cell. A system definition varies slowly compared to the configurations that reference it; most runs have one definition and many configurations, and a run whose composition changes, such as a grand-canonical simulation with particle insertions, has one definition per composition.

For complete field-level structure, see the schema navigation references above.

```text
Simulation
└── model_system: ModelSystem
    ├── system_definitions[]: SystemDefinition
    │     particle_states[], sub_systems[], periodic_boundary_conditions,
    │     representative_configuration ──► Configuration
    ├── configurations[]: Configuration
    │     positions, velocities, step, lattice_vectors, representations[],
    │     system_definition ──► SystemDefinition
    └── representative_configuration ──► Configuration
```

## Links

Three references connect the sections. `Configuration.system_definition` names the system definition that holds the identity of the configuration's particles. `SystemDefinition.representative_configuration` names the configuration from which the structure-dependent properties of the definition (type, dimensionality, symmetry) are determined. `ModelSystem.representative_configuration` names the configuration that stands for the entry, for example in search.

The producer of the archive, usually a parser, states every link, including in an entry with a single configuration. An unset link means that it could not be parsed or inferred: the schema does not fall back to the first or last section, and the properties that depend on an unset link stay unset. Readers use the references directly.

The order of `particle_states` is the particle order of the system definition. Every configuration that references it through `Configuration.system_definition` lists its `positions`, `velocities` and `fractional_coordinates` in that order, and subsystems select particles through `particle_indices` into the same order.

## System Definitions

The `particle_states` subsection contains `ParticleState` instances (typically `AtomState` for atomic systems), one per particle:

```python
--8<-- "snippets/explanation/model_system/model_system/block_01.py"
```

Each `AtomState` can include electronic structure information through the `electronic_state` field. See [Electronic States](electronic_states.md) for details on describing electronic configurations.

The periodic boundary conditions belong to the system definition and apply to every configuration that references it; those configurations then need `lattice_vectors`.

## Configurations

A configuration stores the Cartesian `positions` and, where available, the `velocities` and the source `step`, together with its cell: `lattice_vectors`, the derived extents (`volume`, `area`, `length`) and `fractional_coordinates`. All geometric data is expressed in an implicit Cartesian coordinate system (x, y, z); the frame itself is not stored. Symmetry reported by the simulation code is kept in `parsed_symmetry`. See [Representation Architecture](representation.md) for the coordinate conventions.

### Alternative Representations

The `representations` subsection of a configuration stores `AlternativeRepresentation` instances, which give other cells of the same structure:

```python
--8<-- "snippets/explanation/model_system/model_system/block_02.py"
```

Common use cases are primitive cells with minimal volume, conventional cells following crystallographic standards, and supercells. For bulk systems, normalization adds the primitive and conventional cells to the representative configuration.

## Symmetry Information

The `representative_symmetry` subsection of a system definition describes the space group, point group and Bravais lattice of its representative configuration. It is populated during normalization through the MatID symmetry analyzer:

```python
--8<-- "snippets/explanation/model_system/model_system/block_03.py"
```

The symmetry analysis is governed by a single precision parameter, the plugin configuration `symmetry_tolerance` (spglib's `symprec`, in angstrom). It sets how far atoms and lattice vectors may deviate from an ideal arrangement and still be treated as symmetric: a larger value rounds slightly distorted cells up to a higher symmetry, a smaller value keeps genuinely distinct metrics apart. The default is `0.01`, chosen to absorb typical relaxation noise while still separating cells that differ by more than that. Because this parameter feeds the MatID analysis directly, changing it affects all derived symmetry metadata (Bravais lattice, space group, Wyckoff positions, crystal system, and the material classification), not only a single quantity.

The same `symmetry_tolerance` is reused by the SeeKpath high-symmetry k-point resolution in `KSpace` (see [Numerical Settings](../../schema/numerical_settings.md)). Sharing one value ensures that the k-points and the stored `bravais_lattice` are derived at the same tolerance and therefore classify the structure consistently; if it is retuned, both move together.

## Chemical Formulas

The `chemical_formula` subsection of a root system definition contains a `ChemicalFormula` instance with the composition in several notations (reduced, Hill, anonymous, descriptive). It is generated during normalization from the particle states.

## Hierarchical Sub-systems

The `sub_systems` subsection of a system definition describes compositions where a system contains other systems as components:

```python
--8<-- "snippets/explanation/model_system/model_system/block_04.py"
```

Parent-child relationships are defined by nesting `SystemDefinition` sections in
`sub_systems`, not by their names, branch labels, or bonds. A subsystem's
`particle_indices` identifies its particles using zero-based indices into the
root definition's particle order, even when the subsystem is nested several levels
deep. These are not indices relative to its immediate parent. Subsystems have no
positions of their own: their positions are selected from the configurations that
reference the root definition.

### Hierarchy and Composition Behavior

#### Parser Responsibilities

The parser, or another archive producer, constructs the hierarchy from the
available structural and topology information. It chooses which components to
represent, their parent-child relationships, particle membership, and names.
For example, a molecular simulation parser may use molecule groups, individual
molecules, monomer groups, and individual monomers. These levels are a parser
convention, not a fixed hierarchy required by `SystemDefinition`.

Use `name` to identify the component and `branch_label` to describe its role in
the hierarchy, such as `molecule` or `molecule_group`. Repeated components can
occupy separate sections with the same name and different particle indices.
The producer is responsible for deciding which components should share a name
and which need distinct names; normalization does not infer chemical equivalence
or assign type names.

For molecular hierarchies, we adopt an explicit group section for each component
type, with a separate child section for each occurrence. For example, two
components of type `A` and one of type `B` are stored as:

```text
system
├── group_A
│   ├── A
│   └── A
└── group_B
    └── B
```

Here `A` and `B` are component names, not chemical symbols. The same convention
can be applied to monomer types within a molecule. The parser creates these
group sections, including a group containing only one occurrence; the schema
normalizer does not insert them.

#### Schema Normalization Responsibilities

`Simulation.normalize()` visits each root system definition of the `ModelSystem`
and its descendants. It sets `branch_depth` from the nesting, starting at zero for
the root, and fills missing `composition_formula` values. It does not create, merge,
reorder, or rename subsystems. This hierarchy pass is separate from the chemical
formula in `SystemDefinition.normalize()` and from the structural analysis in
`ModelSystem.normalize()`.

The default composition convention is:

- For a system with children, count its **immediate child names** using
  `name(count)`. The count is the number of child sections with that name,
  not their particle count or the number of descendants at deeper levels.
- For an unnamed child, use its `branch_label`; if both are absent, use
  `Unknown`. If all children lack both fields, fall back to the system's
  resolved particle labels instead.
- For a leaf, count its resolved particle labels, selecting the root particles
  through its `particle_indices` where applicable. If the necessary membership
  or labels are unavailable, the formula remains unset.
- Preserve any pre-set `composition_formula`, including values supplied by a
  parser. Leave it unset to request the schema default. Producers that supply
  formulas must keep them consistent with the final names and hierarchy;
  normalization does not regenerate a stored formula after those change.

##### Counts Follow the Stored Hierarchy

For the hierarchy in [Parser Responsibilities](#parser-responsibilities), the
schema computes `group_A(1)group_B(1)` for the root and `A(2)` and `B(1)` for the
two groups. The groups are components in their own right at the root
level, so normalization does not flatten them into `A(2)B(1)`. If the producer
instead stores `A`, `A`, and `B` directly under the root, that root's default
composition is `A(2)B(1)`.

Thus `composition_formula` describes the stored decomposition, not necessarily
an elemental chemical formula. Elemental composition and its Hill, reduced, or
other chemical notations belong in `chemical_formula` and require resolved
atomic identities.

## Derived Behavior During Normalization

Normalization enriches the sections with derived information, in the order of the NOMAD traversal, which normalizes children before their parents:

1. `SystemDefinition.normalize()` validates the subsystem indices and creates the chemical formulas of each root definition with atomic particle states.
2. `ModelSystem.normalize()` checks every configuration against its system definition (number of positions against number of particles, lattice vectors against periodic boundary conditions) and warns about mismatches. For each root definition with atomic particle states and a representative configuration, it then determines `type` and `dimensionality`, and for bulk systems the `representative_symmetry` together with the primitive and conventional cells and the local symmetry of the representative configuration. A representative configuration outside the `ModelSystem` is skipped with a warning.
3. `Simulation.normalize()` sets `branch_depth` and `composition_formula` along the subsystem trees.

These results depend on the data and links already present in the archive. Normalization does not change any link.

See [Normalization](../../schema_development/normalize.md) for more details on the normalization system across NOMAD simulations schema.

## Quick Start Examples

### Simple Crystal

```python
--8<-- "snippets/explanation/model_system/model_system/block_05.py"
```

### Working with Alternative Representations

```python
--8<-- "snippets/explanation/model_system/model_system/block_06.py"
```

### Heterostructure with Sub-systems

```python
--8<-- "snippets/explanation/model_system/model_system/block_07.py"
```

## Key Quantities for Reading ModelSystem Data

**`representative_configuration` (reference)**: On `ModelSystem`, the configuration that stands for the entry; on `SystemDefinition`, the configuration from which its type, dimensionality and symmetry are determined.

**`type` (string)**: Classification of a system definition, determined on its representative configuration. Common values include:

- `'bulk'`: Three-dimensionally periodic crystal
- `'surface'`: Two-dimensionally periodic surface or slab
- `'molecule / cluster'`: Zero-dimensional molecular or cluster system
- `'active_atom'`: Specific atoms involved in a chemical reaction or property, set by the producer on a subsystem

**`name` (string)**: Producer-supplied component name. The default composition of its parent counts immediate children with the same name together.

**`branch_label` (string)**: Producer-supplied label describing the component's role in the hierarchy, for example `molecule` or `molecule_group`. It does not establish parentage and is used as a composition fallback only when `name` is absent.

**`branch_depth` (integer)**: Depth of a system definition in the hierarchical tree (0 for root, 1 for direct children, etc.).

## Related Pages

- [Representation Architecture](representation.md): Detailed documentation of the geometric representation design
- [Electronic States](electronic_states.md): How to describe electronic configurations of atoms
- [Normalization](../../schema_development/normalize.md): Overview of the normalization system
- [General Schema Overview](../overview.md): Introduction to the NOMAD simulations schema package
