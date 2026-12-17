# Model System

**Purpose:** ModelSystem container with its system definitions (particle identity, system tree) and configurations (positions and cell per frame)


## Relationship map


<div class="uml-diagram-card" markdown="1">

```mermaid
classDiagram
    class AlternativeRepresentation
    class Configuration
    class ElectronicState
    class ModelSystem
    class Representation
    class SubSystemEdge
    class SystemDefinition
    Representation <|-- AlternativeRepresentation
    ModelSystem *-- Configuration : configurations
    ModelSystem *-- SystemDefinition : system_definitions
    SystemDefinition *-- ElectronicState : electronic_state
    SystemDefinition *-- SubSystemEdge : sub_systems
```

<p class="uml-legend__title">Legend</p>
<div class="uml-legend" role="list" aria-label="Diagram relationship legend">
<div class="uml-legend__item" role="listitem"><svg class="uml-legend__swatch" viewBox="0 0 64 16" aria-hidden="true"><line class="uml-legend__line" x1="54" y1="8" x2="22" y2="8"/><path class="uml-legend__head uml-legend__head--open" d="M10 8 L22 2 L22 14 Z"/></svg><span>inheritance (is-a)</span></div>
<div class="uml-legend__item" role="listitem"><svg class="uml-legend__swatch" viewBox="0 0 64 16" aria-hidden="true"><path class="uml-legend__head uml-legend__head--filled" d="M10 8 L16 2 L22 8 L16 14 Z"/><line class="uml-legend__line" x1="22" y1="8" x2="52" y2="8"/></svg><span>composition (has-a)</span></div>
</div>

</div>


## Quantities by Key Sections

### `ModelSystem`

| Section | Description | MetaInfo |
|---|---|---|
| `ModelSystem` | Container of the structures of one simulated system. | [Open in MetaInfo browser](https://nomad-lab.eu/prod/v1/develop/gui/analyze/metainfo/nomad_simulations/section_definitions@nomad_simulations.schema_packages.model_system.ModelSystem){:target="_blank"} |

| Quantity | Type | Description |
|---|---|---|
| `representative_configuration` | Reference | Configuration that stands for the entry, e.g. in search and on the material page. Stated by the parser; unset means unknown. |
| `representative_configuration_index` | m_int32(int32) | Parser input: index of the representative configuration in `configurations`; a negative index counts from the end (`-1` is the last). Resolved into `representative_configuration` and cleared before normalization. |

### `SystemDefinition`

| Section | Description | MetaInfo |
|---|---|---|
| `SystemDefinition` | Identity of the simulated particles: their states, their grouping into subsystems, bonds, formulas, charge and spin, together with the periodic boundary conditions. | [Open in MetaInfo browser](https://nomad-lab.eu/prod/v1/develop/gui/analyze/metainfo/nomad_simulations/section_definitions@nomad_simulations.schema_packages.model_system.SystemDefinition){:target="_blank"} |

| Quantity | Type | Description |
|---|---|---|
| `name` | m_str(str) | Any verbose naming refering to the system. Can be left empty if it is a simple crystal or it can be filled up. For example, an heterostructure of graphene (G) sandwiched in between hexagonal boron nitrides (hBN) slabs could be named 'hBN/G/hBN'. |
| `type` | Enum | Type of the system (atom, bulk, surface, etc.) which is determined by the normalizer on the representative configuration. |
| `dimensionality` | m_int32(int32) | <details><summary>Dimensionality of the system: 0, 1, 2, or 3 dimensions.</summary>Dimensionality of the system: 0, 1, 2, or 3 dimensions. For atomistic systems this<br>is automatically evaluated on the representative configuration by using the<br>topology-scaling algorithm:<br>https://doi.org/10.1103/PhysRevLett.118.106101.</details> |
| `representative_configuration` | Reference | <details><summary>Configuration on which the structure-dependent properties of this system</summary>Configuration on which the structure-dependent properties of this system<br>definition (`type`, `dimensionality`, `representative_symmetry`) are determined.<br>Stated by the parser; unset means unknown. Set on root definitions only: a<br>subsystem shares the configurations of its root and is selected by<br>`particle_indices`.</details> |
| `representative_configuration_index` | m_int32(int32) | <details><summary>Parser input: index of the representative configuration in</summary>Parser input: index of the representative configuration in<br>`ModelSystem.configurations`; a negative index counts from the end. Resolved<br>into `representative_configuration` and cleared before normalization. Set on<br>root definitions only, as `representative_configuration`.</details> |
| `branch_label` | m_str(str) | Label of the specific branch in the hierarchical `SystemDefinition` tree. |
| `branch_depth` | m_int32(int32) | Index refering to the depth of a branch in the hierarchical `SystemDefinition` tree. |
| `particle_indices` | m_int32(int32) (shape: ['*']) | <details><summary>Global indices of the particles that belong to this subsystem,</summary>Global indices of the particles that belong to this subsystem,<br>counted from the root `SystemDefinition`.<br>**Example (SrTiO_3 primitive cell)**<br>parent particle_states   : ['Sr', 'Ti', 'O', 'O', 'O']  # → indices 0-4<br>Ti-only subsystem      : particle_indices = [1]<br>Ti + apical-O subsystem: particle_indices = [1, 4]</details> |
| `n_particles` | m_int32(int32) | Number of particles in the system. |
| `bond_list` | m_int32(int32) (shape: ['*', 2]) | <details><summary>List of pairs of particle indices corresponding to bonded or connected sites</summary>List of pairs of particle indices corresponding to bonded or connected sites<br>(for example as defined by a force field) within this subsystem.<br>For atomistic systems these indices typically refer to atoms. For other particle<br>models they may refer to coarse-grained beads or other particle-like sites.</details> |
| `composition_formula` | m_str(str) | <details><summary>The overall composition of the system with respect to its subsystems.</summary>The overall composition of the system with respect to its subsystems.<br>The syntax for a system composed of X and Y with x and y components of each,<br>respectively, is X(x)Y(y). At the deepest branch in the hierarchy, the<br>composition_formula is expressed in terms of the resolved particle labels.<br>Example: A system composed of 3 water molecules with the following hierarchy<br>TotalSystem<br>\|<br>group_H2O<br>\|   \|   \|<br>H2O H2O H2O<br>has the following compositional formulas at each branch:<br>branch 0, index 0: "Total_System" composition_formula = group_H2O(1)<br>branch 1, index 0: "group_H2O"    composition_formula = H2O(3)<br>branch 2, index 0: "H2O"          composition_formula = H(2)O(1)</details> |
| `total_charge` | m_int32(int32) | Total charge of the system. |
| `total_spin_multiplicity` | m_int_bounded(int) | <details><summary>Spin multiplicity **2S+1** of the total system.</summary>Spin multiplicity **2S+1** of the total system.<br>Here S is the total spin quantum number, so the value describes the system-level<br>total electronic state and is always a strictly positive integer:<br>singlet → 1, doublet → 2, triplet → 3</details> |
| `periodic_boundary_conditions` | m_bool(bool) (shape: [3]) | Denotes whether periodic boundary conditions are applied. Runs over each axis. Applies to every configuration that references this system definition; those configurations need `lattice_vectors`. |

### `Configuration`

| Section | Description | MetaInfo |
|---|---|---|
| `Configuration` | One stored structure of the simulation, typically one frame of a trajectory or one step of an optimization: the particle positions and velocities, and the cell. | [Open in MetaInfo browser](https://nomad-lab.eu/prod/v1/develop/gui/analyze/metainfo/nomad_simulations/section_definitions@nomad_simulations.schema_packages.model_system.Configuration){:target="_blank"} |

| Quantity | Type | Description |
|---|---|---|
| `step` | m_int32(int32) | Source step number of this configuration, e.g. the MD integration step or the geometry-optimization iteration. Leave unset when unknown. |
| `system_definition` | Reference | <details><summary>System definition holding the identity of the particles of this configuration.</summary>System definition holding the identity of the particles of this configuration.<br>The particle order of `positions`, `velocities` and `fractional_coordinates` is<br>the order of `particle_states` in the referenced system definition, which is a<br>root system definition of the same `ModelSystem`; subsystems select their<br>particles through `particle_indices`. Stated by the parser; unset means unknown.</details> |
| `system_definition_index` | m_int32(int32) | Parser input: index of the system definition in `ModelSystem.system_definitions`; a negative index counts from the end. Resolved into `system_definition` and cleared before normalization. |
| `positions` | m_float64(float64) (shape: ['*', 3]) | <details><summary>Cartesian coordinates of all particles in the configuration.</summary>Cartesian coordinates of all particles in the configuration. Values are expressed in<br>an implicit Cartesian coordinate system with axes ordered as (x, y, z). The orientation<br>of this frame is determined by the simulation code or parser that generates the data.<br>Particles are in the order of `particle_states` in the referenced `system_definition`;<br>subsystems of that system definition reference these positions via particle_indices.</details> |
| `velocities` | m_float64(float64) (shape: ['*', 3]) | Velocities of the particles: I.e., the change in cartesian coordinates of the particle position with time. |
| `coordinates_system` | Enum | <details><summary>Coordinate system convention used to interpret the positions quantity.</summary>Coordinate system convention used to interpret the positions quantity. Defaults to 'cartesian',<br>which is used in practice for almost all simulation data.<br>For 'cartesian', positions and lattice_vectors are expressed in an implicit Cartesian frame (x, y, z).<br>\| name       \| description \| dimensionalities \| coordinates \|<br>\|------------\|-------------\|------------------\|-------------\|<br>\| cartesian  \| implicit Cartesian coordinate system \| 1, 2, 3 \| x, y, z \|<br>\| cylindrical\| cylindrical symmetry \| 3 \| r, theta, z \|<br>\| spherical  \| spherical symmetry \| 3 \| r, theta, phi \|<br>\| ellipsoidal\| spherically elongated system \| 3 \| r, theta, phi \|<br>\| polar      \| spherical symmetry \| 2 \| r, theta \|</details> |
| `lattice_vectors` | m_float64(float64) (shape: [3, 3]) | Lattice vectors of the simulated cell, stored as a 3x3 matrix where each row is a lattice vector. The first index runs over each lattice vector (a, b, c). The second index runs over the implicit Cartesian coordinate system (x, y, z), the same frame used for positions. |
| `volume` | m_float64(float64) | Volume of a 3D real space entity. |
| `area` | m_float64(float64) | Area of a 2D real space entity. |
| `length` | m_float64(float64) | Total length of a 1D real space entity. |
| `boundary_area` | m_float64(float64) | Surface area of a 3D real space entity. |
| `boundary_length` | m_float64(float64) | Length of the boundary of a 2D real space entity. |
| `fractional_coordinates` | m_float64(float64) (shape: ['*', 3]) | Fractional coordinates of all atoms in the configuration with respect to the lattice vectors. Values typically range from 0 to 1 within the unit cell, though atoms may lie outside this range in non-periodic directions or due to wrapping conventions. |

### `Representation`

| Section | Description | MetaInfo |
|---|---|---|
| `Representation` | A comprehensive section containing all representation information of a system, including lattice vectors, periodic boundary conditions, positions, and symmetry-related data. | [Open in MetaInfo browser](https://nomad-lab.eu/prod/v1/develop/gui/analyze/metainfo/nomad_simulations/section_definitions@nomad_simulations.schema_packages.model_system.Representation){:target="_blank"} |

| Quantity | Type | Description |
|---|---|---|
| `name` | m_str(str) | Name of the specific representation. This can be used for easy identification. |
| `coordinates_system` | Enum | <details><summary>Coordinate system convention used to interpret the positions quantity.</summary>Coordinate system convention used to interpret the positions quantity. Defaults to 'cartesian',<br>which is used in practice for almost all simulation data.<br>For 'cartesian', positions and lattice_vectors are expressed in an implicit Cartesian frame (x, y, z).<br>\| name       \| description \| dimensionalities \| coordinates \|<br>\|------------\|-------------\|------------------\|-------------\|<br>\| cartesian  \| implicit Cartesian coordinate system \| 1, 2, 3 \| x, y, z \|<br>\| cylindrical\| cylindrical symmetry \| 3 \| r, theta, z \|<br>\| spherical  \| spherical symmetry \| 3 \| r, theta, phi \|<br>\| ellipsoidal\| spherically elongated system \| 3 \| r, theta, phi \|<br>\| polar      \| spherical symmetry \| 2 \| r, theta \|</details> |
| `lattice_vectors` | m_float64(float64) (shape: [3, 3]) | Lattice vectors of the simulated cell, stored as a 3x3 matrix where each row is a lattice vector. The first index runs over each lattice vector (a, b, c). The second index runs over the implicit Cartesian coordinate system (x, y, z), the same frame used for positions. |
| `periodic_boundary_conditions` | m_bool(bool) (shape: [3]) | Denotes whether periodic boundary conditions are applied. Runs over each axis. Requires `lattice_vectors` to be defined, else it is left empty. |
| `volume` | m_float64(float64) | Volume of a 3D real space entity. |
| `area` | m_float64(float64) | Area of a 2D real space entity. |
| `length` | m_float64(float64) | Total length of a 1D real space entity. |
| `boundary_area` | m_float64(float64) | Surface area of a 3D real space entity. |
| `boundary_length` | m_float64(float64) | Length of the boundary of a 2D real space entity. |
| `fractional_coordinates` | m_float64(float64) (shape: ['*', 3]) | Fractional coordinates of all atoms in the system with respect to the lattice vectors. Values typically range from 0 to 1 within the unit cell, though atoms may lie outside this range in non-periodic directions or due to wrapping conventions. |

### `AlternativeRepresentation`

| Section | Description | MetaInfo |
|---|---|---|
| `AlternativeRepresentation` | A representation relative to another, reference representation, typically the original computed system. | [Open in MetaInfo browser](https://nomad-lab.eu/prod/v1/develop/gui/analyze/metainfo/nomad_simulations/section_definitions@nomad_simulations.schema_packages.model_system.AlternativeRepresentation){:target="_blank"} |

| Quantity | Type | Description |
|---|---|---|
| `origin_shift` | m_float64(float64) (shape: [3]) | <details><summary>Translation vector relating the origin of this representation to the reference r...</summary>Translation vector relating the origin of this representation to the reference representation,<br>expressed in fractional coordinates. Together with transformation_matrix, defines how fractional<br>coordinates transform between representations: x_alt = P @ x_ref + p, where both representations<br>use the same implicit Cartesian frame but different lattice vectors. Commonly used to relate<br>input cells to standardized conventional cells in symmetry analysis (e.g., from [spglib](https://spglib.readthedocs.io/en/latest/definition.html)).</details> |
| `transformation_matrix` | m_float64(float64) (shape: [3, 3]) | <details><summary>Transformation matrix P relating lattice vectors between this representation and...</summary>Transformation matrix P relating lattice vectors between this representation and the reference<br>representation. Lattice vectors transform as: (a_alt, b_alt, c_alt) = (a_ref, b_ref, c_ref) @ P^-1.<br>Together with origin_shift, defines how fractional coordinates transform: x_alt = P @ x_ref + p.<br>Both representations use the same implicit Cartesian frame; this matrix only changes how fractional<br>coordinates are expressed relative to different lattice vectors. Commonly used in symmetry analysis<br>to relate input cells to standardized conventional cells (e.g., from [spglib](https://spglib.readthedocs.io/en/latest/definition.html)).</details> |
| `crystal_cell_type` | Enum | Representation type of the cell structure. It might be: - 'primitive' as the primitive unit cell, - 'conventional' as the conventional cell used for referencing. |
| `supercell_matrix` | m_int32(int32) (shape: [3, 3]) | <details><summary>Specifies the matrix that transforms the primitive unit cell into the supercell ...</summary>Specifies the matrix that transforms the primitive unit cell into the supercell in<br>which the actual calculation is performed. In the easiest example, it is a diagonal<br>matrix whose elements multiply the lattice_vectors, e.g., [[3, 0, 0], [0, 3, 0], [0, 0, 3]]<br>is a $3 x 3 x 3$ superlattice.</details> |


## Related Pages

- [ModelSystem](../explanation/model_system/overview.md)
