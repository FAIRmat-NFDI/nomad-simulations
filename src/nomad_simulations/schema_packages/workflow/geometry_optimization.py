import numpy as np
from nomad.datamodel import EntryArchive
from nomad.datamodel.metainfo.workflow import Link, Task
from nomad.metainfo import MEnum, Quantity, SchemaPackage, SubSection
from structlog.stdlib import BoundLogger

from nomad_simulations.schema_packages.properties.energies import BaseEnergy
from nomad_simulations.schema_packages.utils import log

from .general import (
    SerialWorkflow,
    SimulationWorkflow,
    SimulationWorkflowMethod,
    SimulationWorkflowResults,
    WorkflowConvergenceTarget,
)
from .single_point import SinglePoint, SinglePointResults

m_package = SchemaPackage()


class GeometryOptimizationModel(SimulationWorkflowMethod):
    """
    Workflow model describing a geometry optimization.
    """

    label = 'Geometry optimization parameters'

    optimization_type = Quantity(
        type=MEnum('static', 'atomic', 'cell_shape', 'cell_volume'),
        shape=[],
        description="""
        The type of geometry optimization, which denotes what is being optimized.

        Allowed values are:

        | Type                   | Description                               |

        | ---------------------- | ----------------------------------------- |

        | `"static"`             | no optimization |

        | `"atomic"`             | the atomic coordinates alone are updated |

        | `"cell_volume"`         | `"atomic"` + cell lattice parameters are updated isotropically |

        | `"cell_shape"`        | `"cell_volume"` but without the isotropic constraint: all cell parameters are updated |

        """,
    )

    optimization_method = Quantity(
        type=str,
        shape=[],
        description="""
        The method used for geometry optimization. Some known possible values are:
        `"steepest_descent"`, `"conjugate_gradient"`, `"low_memory_broyden_fletcher_goldfarb_shanno"`.
        """,
    )

    n_steps_maximum = Quantity(
        type=int,
        shape=[],
        description="""
        Maximum number of optimization steps.
        """,
    )

    sampling_frequency = Quantity(
        type=int,
        shape=[],
        description="""
        The number of optimization steps between saved outputs.
        """,
    )

    single_point_convergence_targets = SubSection(
        sub_section=WorkflowConvergenceTarget.m_def,
        repeats=True,
        description="""
        SCF convergence targets applied to each subtask (optimization step, MD frame, etc.).

        These targets check SCF convergence within each subtask of a composite workflow.
        For GeometryOptimization, this applies to each optimization step; for MolecularDynamics,
        this would apply to each MD frame; for Phonon, to each displacement calculation.

        During normalization, workflows create SinglePoint tasks for subtasks with SCF iterations,
        and each task evaluates these targets independently. Results are aggregated into
        `is_single_point_converged` via JMESPath: `workflow2.tasks[*].results.convergence[*].is_reached`.

        Common SCF convergence targets:
        - EnergyConvergenceTarget: SCF total energy convergence
        - PotentialConvergenceTarget: Effective potential convergence
        - DensityConvergenceTarget: Electron-density convergence (metric-selected)

        Note: This field should conceptually be available on SimulationWorkflowMethod base class
        for any workflow with SCF subtasks, but is currently only implemented here. This is
        a known schema design limitation.

        See also:
        - `convergence_targets`: Workflow-level convergence (e.g., forces for geometry optimization)
        - `GeometryOptimizationResults.is_single_point_converged`: Aggregated SCF status
        """,
    )


# Backwards-compatible alias used across parser/tests.
class GeometryOptimizationMethod(GeometryOptimizationModel):
    pass


def _ordered_outputs(outputs):
    """Use unique source steps when available, otherwise retain the timing order.

    Repeated or missing steps cannot define a unique order (e.g. restarted runs).
    They retain the existing timing/file-order fallback without inventing steps.
    """
    steps = [getattr(output, 'step', None) for output in outputs]
    if (
        steps
        and all(step is not None for step in steps)
        and len(set(steps)) == len(steps)
    ):
        return sorted(outputs, key=lambda output: output.step)
    return SimulationWorkflow._sort_outputs_by_wall_start(outputs)


class GeometryOptimizationResults(SimulationWorkflowResults):
    _label = 'Geometry optimization results'

    # TODO: This should be an array with shape=['n_steps'] to report convergence
    # status per optimization step, rather than aggregating across all steps.
    # Current implementation collapses per-step information into single boolean.
    is_single_point_converged = Quantity(
        type=bool,
        description="""
        Aggregated SCF convergence status across all optimization steps.

        Returns True if all SCF runs in all optimization steps converged to their
        specified targets (defined in `method.single_point_convergence_targets`).
        Returns False if any SCF run failed to converge. Returns None if no
        convergence data is available.

        This value is computed during normalization by aggregating convergence results
        from all SinglePoint tasks using the JMESPath query:
        `workflow2.tasks[*].results.convergence[*].is_reached`

        The aggregation logic is: `all(all(step_results) for step_results in all_results)`

        Example:
            For a geometry optimization with 3 steps:
            - Step 0: [True, True] (2 SCF targets, both converged)
            - Step 1: [True, True]
            - Step 2: [True, False] (second target failed)
            → is_single_point_converged = False

        Note: This field currently provides only aggregate information. Per-step
        convergence status should be retrieved from individual task results:
        `workflow2.tasks[step_index].results.convergence`

        See also:
        - `method.single_point_convergence_targets`: SCF convergence criteria
        - `is_converged`: Geometry-level convergence status
        - `convergence`: Per-target geometry convergence results
        """,
    )
    n_steps = Quantity(
        type=int,
        shape=[],
        description="""
        Number of saved optimization steps.
        """,
    )

    energies = Quantity(
        type=np.float64,
        unit='joule',
        shape=['n_steps'],
        description="""
        List of energy_total values gathered from the single configuration
        calculations that are a part of the optimization trajectory.
        """,
    )

    steps = Quantity(
        type=np.int32,
        shape=['n_steps'],
        description="""
        Source optimization step corresponding to each saved output, in the same
        order as `energies`. Unique source steps determine the trajectory order;
        repeated or missing steps retain the timing/file-order fallback. This
        array is populated only when every output has a known step. Step values
        may be sparse and need not equal configuration or output list indices.
        """,
    )

    final_energy_difference = Quantity(
        type=np.float64,
        shape=[],
        unit='joule',
        description="""
        The difference in the energy_total between the last two steps during
        optimization.
        """,
    )

    final_force_maximum = Quantity(
        type=np.float64,
        shape=[],
        unit='newton',
        description="""
        The maximum net force in the last optimization step.
        """,
    )

    final_displacement_maximum = Quantity(
        type=np.float64,
        shape=[],
        unit='meter',
        description="""
        The maximum displacement in the last optimization step with respect to previous.
        """,
    )

    def normalize(self, archive: EntryArchive, logger: BoundLogger) -> None:
        outputs = _ordered_outputs(archive.data.outputs)
        if not self.n_steps:
            self.n_steps = len(outputs)

        steps = [getattr(output, 'step', None) for output in outputs]
        if self.steps is None and steps and all(step is not None for step in steps):
            self.steps = steps

        if self.energies is None:
            energies_l = []
            for output in outputs:
                try:
                    energies_l.append(output.total_energies[-1].value.magnitude)
                except Exception:
                    logger.error('Energy not found in outputs.')
                    energies_l = []
                    break
            if energies_l:
                energies = np.array(energies_l)
                self.energies = energies * BaseEnergy.value.unit
                # For single-step or flat trajectories there may be no non-zero energy delta.
                denergies = energies[1:] - energies[: len(energies) - 1]
                if len(denergies) > 0:
                    nonzero_indices = denergies.nonzero()[0]
                    if len(nonzero_indices) > 0:
                        self.final_energy_difference = (
                            denergies[nonzero_indices[-1]] * BaseEnergy.value.unit
                        )
        if self.final_force_maximum is None:
            final_forces = (
                outputs[-1].total_forces[-1]
                if outputs and outputs[-1].total_forces
                else None
            )
            if final_forces is not None:
                force_abs = np.linalg.norm(final_forces.value, axis=1)
                self.final_force_maximum = max(force_abs)


class GeometryOptimization(SerialWorkflow):
    """
    Definitions for geometry optimization workflow.
    """

    _task_label = 'Step'

    method = SubSection(sub_section=GeometryOptimizationMethod.m_def)

    results = SubSection(sub_section=GeometryOptimizationResults.m_def)

    @log
    def map_inputs(self, archive: EntryArchive) -> None:
        if not self.method:
            self.method = GeometryOptimizationMethod()
        logger = self.map_inputs.__annotations__['logger']
        super().map_inputs(archive, logger=logger)

    @log
    def map_outputs(self, archive: EntryArchive) -> None:
        if not self.results:
            self.results = GeometryOptimizationResults()
        logger = self.map_outputs.__annotations__['logger']
        super().map_outputs(archive, logger=logger)

    @log
    def map_tasks(self, archive: EntryArchive) -> None:
        """
        Generate tasks from outputs, ordered by unique source steps when known,
        otherwise by execution timing/file order. Links reference output sections
        directly, independently of configuration storage frequency.
        Falls back to model_system if outputs are not populated.
        """
        # Do not overwrite assigned tasks
        if self.tasks or not archive.data:
            return

        logger = self.map_tasks.__annotations__['logger']

        # Try primary path (outputs) first, then fallback to model_system
        if archive.data.outputs and len(archive.data.outputs) > 0:
            self._map_tasks_from_outputs(archive, logger)
        elif archive.data.model_system and len(archive.data.model_system) > 0:
            self._map_tasks_from_model_system(archive, logger)

    def _map_tasks_from_outputs(
        self, archive: EntryArchive, logger: BoundLogger
    ) -> None:
        """Create output-linked tasks in optimization order."""
        outputs = _ordered_outputs(archive.data.outputs)
        tasks = []
        parent_n = 0
        root_n = 0

        for n, output in enumerate(outputs):
            task = self._create_task_for_output(n, output, archive, logger)
            tasks.append(task)

            # Link tasks based on timing
            parent_n, root_n = self._link_task_by_timing(
                task, output, outputs, tasks, n, parent_n, root_n
            )

        self.tasks.extend(tasks)

    def _create_task_for_output(
        self, n: int, output, archive: EntryArchive, logger: BoundLogger
    ) -> Task:
        """Create appropriate task type (SinglePoint or generic Task) for an output."""
        step = getattr(output, 'step', None)
        task_name = f'{self._task_label} {step if step is not None else n}'
        output_link = Link(name='Outputs', section=output)

        # Create SinglePoint task with convergence analysis if SCF steps present
        if output.get('scf_steps') is not None:
            calculation_task = Task(
                name=task_name,
                outputs=[Link(name='Outputs', section=output)],
            )
            task = SinglePoint(
                name=SinglePoint._task_label,
                outputs=[output_link],
                tasks=[calculation_task],
                results=SinglePointResults(),
            )
            self._add_convergence_to_task(task, logger)
            return task

        # Otherwise create generic task
        return Task(name=task_name, outputs=[output_link])

    def _add_convergence_to_task(self, task: SinglePoint, logger: BoundLogger) -> None:
        """Add convergence analysis to a SinglePoint task."""
        if self.method and self.method.single_point_convergence_targets:
            task.results.convergence = task._resolve_convergence(
                task, self.method.single_point_convergence_targets, logger
            )

    def _map_tasks_from_model_system(
        self, archive: EntryArchive, logger: BoundLogger
    ) -> None:
        """Fallback: create tasks from model_system when outputs not available."""
        logger.info(
            'Creating tasks from model_system (outputs not available). '
            'Task convergence analysis will not be available.'
        )

        for n, model_system in enumerate(archive.data.model_system):
            task = Task(
                name=f'{self._task_label} {n}',
                outputs=[Link(name='Model System', section=model_system)],
            )
            self.tasks.append(task)

    def normalize(self, archive, logger):
        super().normalize(archive, logger)
        # TODO: When is_single_point_converged becomes an array, this should store
        # per-step convergence: [all(step_results) for step_results in single_point_convergence_results]
        # Currently aggregates across all steps into single boolean.
        single_point_convergence_results = archive.m_xpath(
            'workflow2.tasks[*].results.convergence[*].is_reached'
        )
        targets = self.method.single_point_convergence_targets if self.method else None
        if (
            single_point_convergence_results
            and len(single_point_convergence_results) == len(self.tasks)
            and (targets)
            and all(len(x) == len(targets) for x in single_point_convergence_results)
        ):
            all_scf_converged = all(all(x) for x in single_point_convergence_results)
        else:
            all_scf_converged = None
        self.results.is_single_point_converged = all_scf_converged


m_package.__init_metainfo__()
