import pytest
from nomad.datamodel.metainfo.workflow import Link, Task
from nomad.units import ureg

from nomad_simulations.schema_packages.model_system import ModelSystem
from nomad_simulations.schema_packages.outputs import (
    Outputs,
    SCFSteps,
    TrajectoryOutputs,
)
from nomad_simulations.schema_packages.properties.energies import TotalEnergy
from nomad_simulations.schema_packages.properties.forces import TotalForce
from nomad_simulations.schema_packages.workflow.general import EnergyConvergenceTarget
from nomad_simulations.schema_packages.workflow.geometry_optimization import (
    GeometryOptimization,
    GeometryOptimizationMethod,
    GeometryOptimizationResults,
)
from nomad_simulations.schema_packages.workflow.single_point import (
    SinglePoint,
    SinglePointResults,
)


class TestGeometryOptimization:
    @pytest.mark.parametrize(
        'steps, expected_indices, expected_steps',
        [
            ([10, 0, 5], [1, 2, 0], [0, 5, 10]),
            ([0, 5, 0], [0, 1, 2], [0, 5, 0]),
            ([0, None, 10], [0, 1, 2], None),
        ],
    )
    def test_source_steps_align_tasks_results_and_sparse_system_references(
        self, archive, logger, steps, expected_indices, expected_steps
    ):
        archive.data.model_system = [
            ModelSystem(step=0),
            ModelSystem(step=10),
        ]
        archive.data.outputs = [
            TrajectoryOutputs(
                step=step,
                total_energies=[TotalEnergy(value=index + 1)],
                total_forces=[TotalForce(value=[[index + 1, 0, 0]])],
            )
            for index, step in enumerate(steps)
        ]
        source_outputs = list(archive.data.outputs)
        for output in source_outputs:
            matches = [
                system
                for system in archive.data.model_system
                if system.step == output.step
            ]
            if len(matches) == 1:
                output.model_system_ref = matches[0]
            output.normalize(archive, logger)
        archive.workflow2 = GeometryOptimization()
        archive.workflow2.normalize(archive, logger)

        ordered = [source_outputs[index] for index in expected_indices]
        results = archive.workflow2.results
        assert 'steps' not in results.m_def.all_quantities
        assert list(results.energies.magnitude) == [
            output.total_energies[0].value.magnitude for output in ordered
        ]
        assert (
            results.final_force_maximum.to('newton').magnitude
            == (ordered[-1].total_forces[0].value.to('newton').magnitude[0, 0])
        )
        for task, output in zip(archive.workflow2.tasks, ordered):
            assert task.outputs[0].section is output
            assert output.time is None
            if output.step in [None, 5]:
                assert output.model_system_ref is None
            else:
                assert output.model_system_ref.step == output.step

    @pytest.mark.parametrize(
        'threshold, threshold_type, delta_energies, converged',
        [
            (
                1e-6 * ureg.joule,
                'absolute',
                [[1e-8 * ureg.joule], [1e-4 * ureg.joule]],
                [True, False],
            ),
            (1e-6 * ureg.joule, 'absolute', [[1e-8 * ureg.joule], []], [True, None]),
            (1e-6 * ureg.joule, 'absolute', [[1e-4 * ureg.joule], []], [False, None]),
        ],
        ids=[
            'converged_and_failed',
            'converged_and_undetermined',
            'failed_and_undetermined',
        ],
    )
    def test_task_convergence_uses_its_linked_output(
        self, logger, archive, threshold, threshold_type, delta_energies, converged
    ):
        target = EnergyConvergenceTarget()
        target.threshold = threshold
        target.threshold_type = threshold_type
        workflow = GeometryOptimization(
            method=GeometryOptimizationMethod(single_point_convergence_targets=[target])
        )
        archive.workflow2 = workflow
        archive.data.outputs = [
            Outputs(scf_steps=SCFSteps(delta_energies_total=de))
            for de in delta_energies
        ]
        workflow.normalize(archive, logger)

        assert [
            task.results.convergence[0].is_reached for task in workflow.tasks
        ] == converged
        assert workflow.results.is_single_point_converged is (
            all(converged) if None not in converged else None
        )

    @pytest.mark.parametrize(
        'targets, delta_energies',
        [
            (None, []),
            ([EnergyConvergenceTarget(threshold=1e-6 * ureg.joule)], []),
            ([], [[1e-8 * ureg.joule]]),
        ],
        ids=['no_tasks_no_targets', 'no_tasks_targets_set', 'empty_target_list'],
    )
    def test_nothing_checked_leaves_scf_convergence_undetermined(
        self, archive, logger, targets, delta_energies
    ):
        """Without tasks or without targets nothing is checked, so nothing converged."""
        archive.data.outputs = [
            Outputs(scf_steps=SCFSteps(delta_energies_total=de))
            for de in delta_energies
        ]
        method = GeometryOptimizationMethod()
        if targets is not None:
            method.single_point_convergence_targets = targets
        workflow = GeometryOptimization(method=method)
        archive.workflow2 = workflow
        workflow.normalize(archive, logger)
        assert workflow.results.is_single_point_converged is None

    @pytest.mark.parametrize(
        'energies, ref_energy, ref_energy_diff',
        [
            ([1, 2, 3], 2, 1),
            ([None, 2, 3], 3, 1),
            ([1, 2, 2], 2, 1),
            ([1, 1, 1], 1, None),
            ([1, 2e18 * ureg('hartree'), 3], 8.71948944441434, -5.719489444414339),
        ],
    )
    def test_energies(self, logger, archive, energies, ref_energy, ref_energy_diff):
        archive.data.outputs = [
            Outputs(total_energies=[TotalEnergy(value=e)]) for e in energies
        ]
        workflow = GeometryOptimization()
        workflow.normalize(archive, logger)
        assert isinstance(workflow.results, GeometryOptimizationResults)
        if ref_energy:
            assert workflow.results.energies is not None
            assert workflow.results.energies[1].magnitude == ref_energy
        else:
            assert workflow.results.energies is None
        if ref_energy_diff:
            assert workflow.results.final_energy_difference.magnitude == ref_energy_diff
        else:
            assert workflow.results.final_energy_difference is None

    def test_single_step_trajectory_no_energy_diff(self, logger, archive):
        archive.data.outputs = [Outputs(total_energies=[TotalEnergy(value=1)])]
        workflow = GeometryOptimization()
        workflow.normalize(archive, logger)

        assert isinstance(workflow.results, GeometryOptimizationResults)
        assert workflow.results.energies is not None
        assert len(workflow.results.energies) == 1
        assert workflow.results.final_energy_difference is None

    def test_flat_trajectory(self, logger, archive):
        """Test full normalization of a trajectory where all energies are identical.

        Mirrors a relaxation whose ionic steps do not change the energy: the
        energies are recorded but no `final_energy_difference` is set.
        """
        energy = (-10.8234 * ureg('eV')).to('joule').magnitude
        archive.data.outputs = [
            Outputs(total_energies=[TotalEnergy(value=energy)], scf_steps=SCFSteps())
            for _ in range(3)
        ]
        workflow = GeometryOptimization()
        workflow.normalize(archive, logger)

        assert isinstance(workflow.results, GeometryOptimizationResults)
        assert len(workflow.results.energies) == 3
        assert workflow.results.final_energy_difference is None
        assert len(workflow.tasks) == 3
        assert all(isinstance(t, SinglePoint) for t in workflow.tasks)

    @pytest.mark.parametrize('output_class', [Outputs, TrajectoryOutputs])
    def test_normalize_outputs_without_timing(self, logger, archive, output_class):
        """Test full normalization when outputs carry no wall-time information.

        Timing-based linking is skipped, but the serial fallback still
        connects each task to its predecessor.
        """
        archive.data.outputs = [
            output_class(
                total_energies=[TotalEnergy(value=e)],
                scf_steps=SCFSteps(),
                **({'step': step} if output_class is TrajectoryOutputs else {}),
            )
            for step, e in zip([0, 5, 10], [1, 2, 3])
        ]
        workflow = GeometryOptimization()
        workflow.normalize(archive, logger)

        assert len(workflow.tasks) == 3
        for previous_task, task in zip(workflow.tasks, workflow.tasks[1:]):
            assert len(task.inputs) == 1
            assert task.inputs[0].name == 'Linked task'
            assert task.inputs[0].section == previous_task
        assert workflow.results.final_energy_difference.magnitude == 1
        assert isinstance(workflow.results, GeometryOptimizationResults)
        if output_class is TrajectoryOutputs:
            assert [output.step for output in archive.data.outputs] == [0, 5, 10]
            assert all(output.time is None for output in archive.data.outputs)
        for task, output in zip(workflow.tasks, archive.data.outputs):
            assert task.outputs[0].section is output

    def test_map_tasks_with_missing_timestamps(self, logger, archive):
        archive.data.outputs = [
            Outputs(wall_start=0.0, wall_end=1.0),
            Outputs(wall_start=None, wall_end=1.0),
        ]

        workflow = GeometryOptimization()
        workflow.normalize(archive, logger)

        assert len(workflow.tasks) == 2
        assert workflow.tasks[1].outputs[0].section == archive.data.outputs[1]
        assert workflow.tasks[1].inputs[0].section == workflow.tasks[0]

    def test_map_tasks_fallback_to_model_system_when_outputs_missing(
        self, logger, archive
    ):
        """Test task creation from model_system when outputs not available (CLI context)."""
        # Set up archive with model_systems but no outputs (simulates CLI/parser context)
        archive.data.model_system = [ModelSystem(), ModelSystem(), ModelSystem()]
        archive.data.outputs = []  # Empty outputs - CLI context scenario

        workflow = GeometryOptimization()
        workflow.normalize(archive, logger)

        # Verify tasks were created from model_system
        assert len(workflow.tasks) == 3, 'Should create 3 tasks from 3 model systems'
        assert all(t.name.startswith('Saved configuration') for t in workflow.tasks), (
            'Task names should follow pattern'
        )
        assert all(len(t.outputs) == 1 for t in workflow.tasks), (
            'Each task should have one output link'
        )
        assert workflow.tasks[0].outputs[0].name == 'Model System', (
            'Output should be linked to Model System'
        )

    def test_create_task_for_output_without_scf_steps(self, logger, archive):
        """Test that generic Task is created when output has no SCF steps."""
        workflow = GeometryOptimization()
        output = Outputs()  # No scf_steps attribute

        task = workflow._create_task_for_output(0, output, archive, logger)

        assert isinstance(task, Task)
        assert not isinstance(task, SinglePoint)
        assert task.name == 'Saved configuration 0'
        assert len(task.outputs) == 1
        assert task.outputs[0].name == 'Outputs'

    def test_create_task_for_output_with_scf_steps(self, logger, archive):
        """Test that SinglePoint task is created when output has SCF steps."""
        workflow = GeometryOptimization()
        output = Outputs()
        output.scf_steps = SCFSteps()  # Has scf_steps

        task = workflow._create_task_for_output(0, output, archive, logger)

        assert isinstance(task, SinglePoint)
        assert task.name == 'Calculation'
        assert len(task.outputs) == 1
        assert task.outputs[0].name == 'Outputs'
        assert isinstance(task.results, SinglePointResults)
        assert len(task.tasks) == 1
        assert task.tasks[0].name == 'Saved configuration 0'
        assert task.tasks[0].outputs[0].section == output

    def test_link_task_by_timing_no_timing_info(self, logger, archive):
        """Test that no linking occurs when timing info is missing."""
        workflow = GeometryOptimization()
        task = Task(name='Test Task')
        output = Outputs()  # No wall_start or wall_end
        outputs = [output]
        tasks = [task]

        parent_n, root_n = workflow._link_task_by_timing(
            task, output, outputs, tasks, 0, 0, 0
        )

        assert len(task.inputs) == 0
        assert parent_n == 0
        assert root_n == 0

    def test_link_task_by_timing_sequential_execution(self, logger, archive):
        """Test task linking when tasks execute sequentially (tstart >= tend)."""
        workflow = GeometryOptimization()

        # Create three outputs with sequential timing (in seconds)
        output0 = Outputs()
        output0.wall_start = 0.0
        output0.wall_end = 600.0  # 10 minutes

        output1 = Outputs()
        output1.wall_start = 600.0  # Starts when output0 ends
        output1.wall_end = 1200.0

        output2 = Outputs()
        output2.wall_start = 1200.0  # Starts when output1 ends
        output2.wall_end = 1800.0

        outputs = [output0, output1, output2]

        task0 = Task(name='Step 0', outputs=[Link(name='Outputs', section=output0)])
        task1 = Task(name='Step 1', outputs=[Link(name='Outputs', section=output1)])
        task2 = Task(name='Step 2', outputs=[Link(name='Outputs', section=output2)])

        tasks = [task0, task1, task2]

        # Link task1 (should link to task0)
        parent_n, root_n = workflow._link_task_by_timing(
            task1, output1, outputs, tasks, 1, 0, 0
        )

        assert len(task1.inputs) == 1
        assert task1.inputs[0].section == task0
        assert parent_n == 1
        assert root_n == 0

        # Link task2 (should link to task1)
        parent_n, root_n = workflow._link_task_by_timing(
            task2, output2, outputs, tasks, 2, parent_n, root_n
        )

        assert len(task2.inputs) == 1
        assert task2.inputs[0].section == task1
        assert parent_n == 2
        assert root_n == 1

    def test_link_task_by_timing_parallel_execution(self, logger, archive):
        """Test task linking when tasks execute in parallel (overlap in time)."""
        workflow = GeometryOptimization()

        # Create outputs with overlapping timing (parallel execution)
        output0 = Outputs()
        output0.wall_start = 0.0
        output0.wall_end = 1200.0  # 20 minutes

        output1 = Outputs()
        output1.wall_start = 300.0  # Starts 5 minutes in, before output0 ends
        output1.wall_end = 900.0

        output2 = Outputs()
        output2.wall_start = 480.0  # Starts 8 minutes in, before output0 ends
        output2.wall_end = 1080.0

        outputs = [output0, output1, output2]

        task0 = Task(name='Step 0', outputs=[Link(name='Outputs', section=output0)])
        task1 = Task(name='Step 1', outputs=[Link(name='Outputs', section=output1)])
        task2 = Task(name='Step 2', outputs=[Link(name='Outputs', section=output2)])

        tasks = [task0, task1, task2]

        # Link task1 (parallel to task0, should link to root)
        parent_n, root_n = workflow._link_task_by_timing(
            task1, output1, outputs, tasks, 1, 0, 0
        )

        assert len(task1.inputs) == 0  # Links to empty range [0:0]
        assert parent_n == 0
        assert root_n == 0

        # Link task2 (parallel to task0, should link to root)
        parent_n, root_n = workflow._link_task_by_timing(
            task2, output2, outputs, tasks, 2, parent_n, root_n
        )

        assert len(task2.inputs) == 0  # Links to empty range [0:0]

    def test_map_tasks_from_model_system(self, logger, archive):
        """Test _map_tasks_from_model_system helper method directly."""
        archive.data.model_system = [ModelSystem(), ModelSystem()]
        workflow = GeometryOptimization()

        workflow._map_tasks_from_model_system(archive, logger)

        assert len(workflow.tasks) == 2
        assert all(t.name.startswith('Saved configuration') for t in workflow.tasks)
        assert all(t.outputs[0].name == 'Model System' for t in workflow.tasks)

    def test_map_tasks_from_outputs(self, logger, archive):
        """Test _map_tasks_from_outputs helper method directly."""
        # Create outputs with timing (in seconds)
        output0 = Outputs()
        output0.wall_start = 0.0
        output0.wall_end = 600.0  # 10 minutes

        output1 = Outputs()
        output1.wall_start = 600.0  # Starts when output0 ends
        output1.wall_end = 1200.0

        archive.data.outputs = [output0, output1]
        workflow = GeometryOptimization()

        workflow.normalize(archive, logger)

        assert len(workflow.tasks) == 2
        assert workflow.tasks[0].name == 'Saved configuration 0'
        assert workflow.tasks[1].name == 'Saved configuration 1'
        # Task 1 should be linked to Task 0
        assert len(workflow.tasks[1].inputs) == 1
        assert workflow.tasks[1].inputs[0].section == workflow.tasks[0]
