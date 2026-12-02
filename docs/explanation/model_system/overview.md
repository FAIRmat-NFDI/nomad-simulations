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

The `ModelSystem` class represents the physical system that serves as input for simulation calculations in NOMAD. It provides a comprehensive description of the atomic or coarse-grained structure, including particle positions, cell geometry, symmetry information, and chemical composition.

For complete field-level structure, see the schema navigation references above.

`ModelSystem` combines two fundamental capabilities: geometric representation (from the `Representation` class) and hierarchical navigation (from the `System` class). This means each model system has direct access to its geometric data (lattice vectors, particle positions, periodic boundary conditions) while also supporting navigation through subsystem hierarchies and alternative geometric views.

A `ModelSystem` can represent various types of systems: bulk crystals, surfaces, molecules, clusters, or complex hierarchical structures.

## Key Design Features

**Direct Property Access**: `ModelSystem` provides immediate access to geometric properties like `lattice_vectors`, `positions`, and `periodic_boundary_conditions` without requiring navigation through nested subsections. This reflects the fact that a model system fundamentally is a geometric entity.

**Hierarchical Navigation**: Systems can be nested through the `sub_systems` subsection, enabling the description of complex structures like interfaces, heterostructures, or active sites within bulk materials. This navigation happens vertically through the system hierarchy, with each subsystem being itself a complete `ModelSystem`.

**Alternative Representations**: Each `ModelSystem`, at any level of the hierarchy, can have alternative geometric views (primitive cells, conventional cells, supercells) stored in the `representations` subsection. This provides lateral navigation to different geometric perspectives of the same physical system without changing your position in the hierarchy.

**Automatic Normalization**: When `is_representative=True`, the normalization process automatically generates symmetry information, chemical formulas, primitive/conventional cell representations, and system classification (bulk, surface, molecule, etc.).

## Key Components

### Geometric and Structural Properties (via Representation)

The `ModelSystem` inherits all geometric properties from the `Representation` base class, providing direct access to:

- **Cell geometry**: `lattice_vectors`, `periodic_boundary_conditions`
- **Particle positions**: `positions` (Cartesian coordinates), `fractional_coordinates` (relative to lattice vectors)
- **Symmetry information**: `wyckoff_letters`, `equivalent_atoms`
- **Geometric measures**: `volume`, `area`, `length`

All geometric data follows a simple convention: values are expressed in an implicit Cartesian coordinate system (x, y, z). The frame itself is not stored—it's just the convention used to interpret the numbers.

See [Representation Architecture](representation.md) for detailed documentation of coordinate systems, these properties, and the design philosophy behind the unified architecture.

### Particle States

The `particle_states` subsection contains `ParticleState` instances (typically `AtomsState` for atomic systems) that describe each particle or group of particles in the system:

```python
--8<-- "snippets/explanation/model_system/model_system/block_01.py"
```

Each `AtomsState` can include electronic structure information through the `electronic_state` field. See [Electronic States](electronic_states.md) for details on describing electronic configurations.

### Alternative Representations

The `representations` subsection stores `AlternativeRepresentation` instances that provide different geometric views of the same physical system:

```python
--8<-- "snippets/explanation/model_system/model_system/block_02.py"
```

Common use cases include:

- Primitive cells with minimal volume
- Conventional cells following crystallographic standards
- Supercells for defect calculations or large-scale simulations

### Symmetry Information

The `symmetry` subsection contains a `Symmetry` instance that describes the space group, point group, and Bravais lattice of the system. This information is typically populated automatically during normalization through integration with the MatID symmetry analyzer:

```python
--8<-- "snippets/explanation/model_system/model_system/block_03.py"
```

The symmetry analysis is governed by a single precision parameter, the plugin configuration `symmetry_tolerance` (spglib's `symprec`, in angstrom). It sets how far atoms and lattice vectors may deviate from an ideal arrangement and still be treated as symmetric: a larger value rounds slightly distorted cells up to a higher symmetry, a smaller value keeps genuinely distinct metrics apart. The default is `0.01`, chosen to absorb typical relaxation noise while still separating cells that differ by more than that. Because this parameter feeds the MatID analysis directly, changing it affects all derived symmetry metadata (Bravais lattice, space group, Wyckoff positions, crystal system, and the material classification), not only a single quantity.

The same `symmetry_tolerance` is reused by the SeeKpath high-symmetry k-point resolution in `KSpace` (see [Numerical Settings](../../schema/numerical_settings.md)). Sharing one value ensures that the k-points and the stored `bravais_lattice` are derived at the same tolerance and therefore classify the structure consistently; if it is retuned, both move together.

### Chemical Formulas

The `chemical_formula` subsection contains a `ChemicalFormula` instance providing various representations of the system's composition:

- Reduced formula (e.g., "SiO2")
- Hill notation
- Anonymous formula (e.g., "A2B")
- Descriptive formula

These are generated automatically during normalization based on the particle states.

### Hierarchical Sub-systems

The `sub_systems` subsection enables description of hierarchical compositions where a system contains other systems as components. This provides vertical navigation through the physical decomposition of the system:

```python
--8<-- "snippets/explanation/model_system/model_system/block_04.py"
```

Parent-child relationships are defined by nesting `ModelSystem` sections in
`sub_systems`, not by their names, branch labels, or bonds. A subsystem's
`particle_indices` identifies its particles using zero-based indices into the
root system's particle arrays, even when the subsystem is nested several levels
deep. These are not indices relative to its immediate parent. Each subsystem can
also have alternative geometric views in `representations`; those views do not
add levels to the subsystem tree.

### Hierarchy and Composition Behavior

#### Parser Responsibilities

The parser, or another archive producer, constructs the hierarchy from the
available structural and topology information. It chooses which components to
represent, their parent-child relationships, particle membership, and names.
For example, a molecular simulation parser may use molecule groups, individual
molecules, monomer groups, and individual monomers. These levels are a parser
convention, not a fixed hierarchy required by `ModelSystem`.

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

`Simulation.normalize()` visits each root in `model_system` and its descendants.
It sets `branch_depth` from the nesting, starting at zero for the root, and fills
missing `composition_formula` values. It does not create, merge, reorder, or
rename subsystems. This hierarchy pass is separate from the representative-system
geometry, symmetry, and chemical-formula analysis in `ModelSystem.normalize()`.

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

When `is_representative=True`, normalization enriches a `ModelSystem` with derived information that is expected from a complete structural description.

This includes:

1. **Validated particle-state organization**: particle-state information is checked and arranged consistently.
2. **System type and dimensionality**: the system is classified as bulk, surface, molecule, and so on, together with its effective dimensionality.
3. **Symmetry information and standard cells**: bulk systems can gain symmetry metadata together with primitive and conventional cell representations.
4. **Chemical formulas**: composition summaries are derived from the populated particle states.

These derived results depend on the structural data already present in the archive. For example, symmetry analysis depends on valid geometry, and chemical formulas depend on the available particle-state information.

The representative may be at any index. Normalization honors one explicit
`is_representative` flag, or a valid `Simulation.representative_system_index`
when no flags are supplied. Without either selection, it warns and uses the
last stored structure. Selection is prepared before model-system analysis so
the representative is analyzed on the first normalization pass; its stored
index is always nonnegative. Ambiguous or conflicting selections are diagnosed.

Any parser/producer may select the appropriate frame. It is responsible for
supplying the identity and hierarchy needed to analyze that selection. The
schema warns if the selected frame
lacks positions, identity needed for analysis, or a hierarchy present on another
frame; inconsistent particle/position counts produce an error. It does not move
payloads or select another structure to hide incomplete data. An explicit
hierarchy is not required for every simple atomic or crystalline system.

For saved configuration series, optional `step` identifies the source
process/iteration step and `time` records physical simulation time in ps.
Neither is an archive list index or an execution timestamp. These coordinates
can order structure-only tasks and retain configuration provenance. Physical
outputs identify their actual system and method through `model_system_ref` and
`model_method_ref`; no reverse references or mirrored target coordinates are
required. Output steps/times order the property observations independently.
An initial/final structure without properties need not have an output section.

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

**`is_representative` (boolean)**: Indicates whether this `ModelSystem` undergoes full normalization, including symmetry analysis and formula generation. It is typically `True` for the primary system description and `False` for sub-systems or intermediate calculations.

**`type` (string)**: Describes the role of this system in the context of hierarchical compositions. Common values include:

- `'bulk'`: Three-dimensionally periodic crystal
- `'surface'`: Two-dimensionally periodic surface or slab
- `'molecule / cluster'`: Zero-dimensional molecular or cluster system
- `'active_atom'`: Specific atoms involved in a chemical reaction or property
- `'region'`: A spatial region within a larger system

**`name` (string)**: Producer-supplied component name. The default composition of its parent counts immediate children with the same name together.

**`branch_label` (string)**: Producer-supplied label describing the component's role in the hierarchy, for example `molecule` or `molecule_group`. It does not establish parentage and is used as a composition fallback only when `name` is absent.

**`branch_depth` (integer)**: Depth of this system in the hierarchical tree (0 for root, 1 for direct children, etc.).

## Related Pages

- [Representation Architecture](representation.md): Detailed documentation of the geometric representation design
- [Electronic States](electronic_states.md): How to describe electronic configurations of atoms
- [Normalization](../../schema_development/normalize.md): Overview of the normalization system
- [General Schema Overview](../overview.md): Introduction to the NOMAD simulations schema package
