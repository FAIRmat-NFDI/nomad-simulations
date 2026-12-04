# Outputs

Outputs describe calculated properties of a system configuration. Workflow tasks
link to those observations, while workflow results collect aggregate properties
and analysis. This distinction lets properties and saved structures have
different sampling frequencies.

For section relationships and quantity definitions, see the generated
[Outputs reference](../../schema/outputs.md). See the
[workflow explanation](../workflow/overview.md) for task ordering and links.

## Observations and Saved Structures

An output's `model_system_ref` identifies the structure associated with that
observation; `model_method_ref` identifies its computational method. Producers
establish these links from the source records. Several observations may reuse a
structure or method, and an observation may have no saved structure.

For example, a source may report energies at steps 0, 5 and 10 but save structures
only at steps 0 and 10. The observation at step 5 remains useful without a
structure reference. Equal array lengths or matching coordinate values alone do
not establish a physical association.

A static output can use the sole available system when no explicit reference is
supplied. With several candidate systems, the producer supplies the link.

## Source Coordinates

`TrajectoryOutputs` represents observations in an ordered progression, including
geometry optimization and molecular dynamics. A source step can be sparse, start
at a nonzero offset or repeat after a restart. It does not identify an archive
list position, and physical time is optional.

Saved structures may have their own coordinates, including when no calculated
properties exist. Their purpose and representative selection are explained in
[Model System](../model_system/overview.md#derived-behavior-during-normalization).
An output's structure reference remains authoritative; mirrored coordinates and
reverse links are not required.

## Configurations and SCF Iterations

One configuration can require many self-consistent iterations. Its total-energy
results belong in `total_energies`, while `scf_steps`, when present, records the
iteration history for that same configuration:

```text
TrajectoryOutputs(step=0)
    total_energies -> TotalEnergy
    scf_steps     -> SCFSteps       # when an SCF calculation is performed

TrajectoryOutputs(step=5)
    total_energies -> TotalEnergy
    scf_steps     -> SCFSteps
```

SCF iterations do not become additional trajectory configurations. Classical MD
generally has no SCF history; electronic-structure MD may have one for each
configuration. Repeated `total_energies` entries do not define either an SCF axis
or a trajectory axis, and their ordering is not prescribed by the schema.

Energy components belong in each energy's `contributions`; these need not be
exhaustive, so their sum need not equal the reported total. The
[geometry-optimization results explanation](../workflow/overview.md#geometry-optimization-results)
describes how available total-energy values are collected across observations.
