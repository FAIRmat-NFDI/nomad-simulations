# Workflow Overview

This section explains how workflow structures organize multi-step simulation data in NOMAD-Simulations.

## Physical Data and Task Links

Calculated properties live in `archive.data.outputs`; saved structures live in
`archive.data.model_system`. A generated task's `outputs[].section` references
its physical output directly. The output's system/method references identify
its associated structure and method, independently of storage frequency.
Workflow results under `archive.workflow2.results` contain aggregate properties
and analysis. See [Outputs](../outputs/overview.md) for observation and SCF
semantics.

## Ordering Generated Tasks

Serial trajectory workflows order generated tasks using complete, unique source
steps. When steps are incomplete, complete unique physical times can establish
order; otherwise storage order is retained. Repeated steps retain source order
so restarted segments are not mixed together. Ordering creates views of saved
records without moving sections or changing their archive paths.

Geometry optimization can generate tasks from saved structures when outputs
are absent. A task label uses a known source step or time; `Task <ordinal>` is
a display fallback when neither is available. This ordinal is not a reported
simulation step.

Each task in a serial workflow depends on its immediate predecessor, while
retaining any structure/method inputs. Generic and parallel workflows support
branching; a serial parent can contain a parallel child stage.

## Geometry-Optimization Results

The initial structure is the earliest available saved configuration unless the
producer supplies it explicitly. It is independent of the representative used
for structural analysis.

Optimization iterations, saved structures, output observations and energy
samples can have different counts. A separately supplied total-energy series is
preserved with its own sampling. When deriving an absent series from outputs,
the normalizer visits observations in trajectory order and uses the last
`TotalEnergy` entry in each output when it has a value. This is the normalizer's
selection convention, not a general ordering of repeated energy entries.

For how convergence checks choose their source values, see
[Convergence Data Paths](convergence.md#convergence-data-paths). Field definitions
and dimensions remain in the generated
[Geometry Optimization reference](../../schema/workflow_geometry_optimization.md).

## Pages in This Section

- [Convergence Targets](convergence.md)

## Schema Navigation References

- [Workflow](../../schema/workflow.md)
- [Beyond-DFT Workflow Family](../../schema/workflow_beyond_dft.md)
- [Beyond-HF Workflow Family](../../schema/workflow_beyond_hf.md)
- [Elastic Workflow](../../schema/workflow_elastic.md)
- [Equation of State Workflow](../../schema/workflow_equation_of_state.md)
- [Geometry Optimization Workflow](../../schema/workflow_geometry_optimization.md)
- [Molecular Dynamics Workflow](../../schema/workflow_molecular_dynamics.md)
- [Phonon Workflow](../../schema/workflow_phonon.md)
- [Photon Polarization Workflow](../../schema/workflow_photon_polarization.md)
- [Single-Point Workflow](../../schema/workflow_single_point.md)
- [Thermodynamics Workflow](../../schema/workflow_thermodynamics.md)
- [Workflow Convergence](../../schema/workflow_convergence.md)
- [Workflow Trajectory Properties](../../schema/workflow_trajectory.md)

## Related Pages

- [Simulation Entry](../simulation_entry.md)
