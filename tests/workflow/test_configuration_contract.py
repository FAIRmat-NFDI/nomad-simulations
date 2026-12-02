import numpy as np
import pytest
from nomad.datamodel import EntryArchive, EntryMetadata
from nomad.datamodel.metainfo.workflow import Link, Task
from nomad.normalizing.metainfo import MetainfoNormalizer
from nomad.units import ureg

from nomad_simulations.schema_packages.atoms_state import AtomsState
from nomad_simulations.schema_packages.general import Simulation
from nomad_simulations.schema_packages.model_system import ModelSystem
from nomad_simulations.schema_packages.outputs import SCFSteps, TrajectoryOutputs
from nomad_simulations.schema_packages.properties import TotalForce
from nomad_simulations.schema_packages.workflow.general import (
    EnergyConvergenceTarget,
    ForceConvergenceTarget,
    ParallelWorkflow,
    SerialWorkflow,
    SimulationWorkflow,
)
from nomad_simulations.schema_packages.workflow.geometry_optimization import (
    GeometryOptimization,
    GeometryOptimizationMethod,
    GeometryOptimizationResults,
)
from nomad_simulations.schema_packages.workflow.molecular_dynamics import (
    MolecularDynamics,
)


@pytest.mark.parametrize(
    'workflow_class', [SerialWorkflow, GeometryOptimization, MolecularDynamics]
)
def test_serial_edges_ignore_conflicting_execution_clocks(
    workflow_class, archive, logger
):
    archive.data.outputs = [
        TrajectoryOutputs(step=step, wall_start=start, wall_end=end)
        for step, start, end in [(0, 0, 10), (5, 11, 20), (10, 5, 6)]
    ]
    workflow = workflow_class()
    archive.workflow2 = workflow
    workflow.normalize(archive, logger)
    workflow.normalize(archive, logger)
    for previous, task in zip(workflow.tasks, workflow.tasks[1:]):
        assert [link.section for link in task.inputs if link.name == 'Linked task'] == [
            previous
        ]


def test_serial_edges_preserve_data_inputs_and_repair_nonserial_links(
    archive, logger, caplog
):
    system = ModelSystem()
    archive.data.model_system = [system]
    first, second, third = [Task(name=name) for name in ['first', 'second', 'third']]
    second.inputs = [Link(name='Structure', section=system)]
    third.inputs = [Link(name='Wrong predecessor', section=first)]
    workflow = SerialWorkflow(tasks=[first, second, third])
    workflow.normalize(archive, logger)
    assert second.inputs[0].section is system
    assert second.inputs[-1].section is first
    assert [link.section for link in third.inputs] == [second]
    assert 'non-predecessor dependency' in caplog.text


def test_parallel_and_generic_workflows_allow_branching(archive, logger):
    archive.data.outputs = [
        TrajectoryOutputs(step=step, wall_start=step, wall_end=step + 1)
        for step in [0, 5, 10]
    ]
    parallel = ParallelWorkflow()
    parallel.normalize(archive, logger)
    assert all(
        not any(link.name == 'Linked task' for link in task.inputs)
        for task in parallel.tasks
    )
    root, left, right = [Task(name=name) for name in ['root', 'left', 'right']]
    left.inputs = [Link(section=root)]
    right.inputs = [Link(section=root)]
    generic = SimulationWorkflow(tasks=[root, left, right])
    generic.normalize(archive, logger)
    assert left.inputs[0].section is root
    assert right.inputs[0].section is root


def test_serial_container_can_include_a_parallel_child(archive, logger):
    root, left, right = [Task(name=name) for name in ['root', 'left', 'right']]
    left.inputs = [Link(section=root)]
    right.inputs = [Link(section=root)]
    child = ParallelWorkflow(tasks=[root, left, right])
    following = Task(name='following')
    serial = SerialWorkflow(tasks=[child, following])
    serial.normalize(archive, logger)
    assert following.inputs[0].section is child
    assert left.inputs[0].section is root
    assert right.inputs[0].section is root


def test_time_only_sparse_links_and_workflow_order(archive, logger):
    archive.data.model_system = [ModelSystem(time=10), ModelSystem(time=0)]
    archive.data.outputs = [TrajectoryOutputs(time=time) for time in [10, 0, 5]]
    archive.data.outputs[0].model_system_ref = archive.data.model_system[0]
    archive.data.outputs[1].model_system_ref = archive.data.model_system[1]
    for output in archive.data.outputs:
        output.normalize(archive, logger)
    assert archive.data.outputs[0].model_system_ref is archive.data.model_system[0]
    assert archive.data.outputs[1].model_system_ref is archive.data.model_system[1]
    assert archive.data.outputs[2].model_system_ref is None
    workflow = GeometryOptimization()
    workflow.normalize(archive, logger)
    assert [
        task.outputs[0].section.time.to('ps').magnitude for task in workflow.tasks
    ] == [0, 5, 10]
    assert workflow.method.initial_system is archive.data.model_system[1]
    assert all(output.step is None for output in archive.data.outputs)


@pytest.mark.parametrize(
    'coordinates, label',
    [({'step': 10}, 'Step 10'), ({'time': 2.5}, 'Time 2.5 ps')],
)
def test_structure_only_task_uses_its_source_coordinate(
    coordinates, label, archive, logger
):
    archive.data.model_system = [ModelSystem(**coordinates)]
    workflow = GeometryOptimization()
    workflow.normalize(archive, logger)
    assert workflow.tasks[0].name == label
    assert workflow.tasks[0].outputs[0].section is archive.data.model_system[0]
    assert workflow.results.energies is None
    assert workflow.results.n_steps is None


def test_convergence_relative_and_absolute_roots_follow_final_output(archive, logger):
    archive.data.outputs = [
        TrajectoryOutputs(
            step=step,
            scf_steps=SCFSteps(delta_energies_total=[value]),
            total_forces=[TotalForce(value=[[value, 0, 0]])],
        )
        for step, value in [(10, 10.0), (0, 0.1), (5, 0.1)]
    ]
    workflow = GeometryOptimization(
        method=GeometryOptimizationMethod(
            convergence_targets=[
                EnergyConvergenceTarget(
                    threshold=1 * ureg.joule, threshold_type='absolute'
                ),
                ForceConvergenceTarget(
                    threshold=1 * ureg.newton, threshold_type='maximum'
                ),
            ]
        )
    )
    archive.workflow2 = workflow
    workflow.normalize(archive, logger)
    assert workflow.results.is_converged is False
    assert [result.is_reached for result in workflow.results.convergence] == [
        False,
        False,
    ]


def test_missing_final_convergence_value_does_not_use_an_older_output(archive, logger):
    archive.data.outputs = [
        TrajectoryOutputs(step=10),
        TrajectoryOutputs(step=0, scf_steps=SCFSteps(delta_energies_total=[0.1])),
    ]
    workflow = GeometryOptimization(
        method=GeometryOptimizationMethod(
            convergence_targets=[EnergyConvergenceTarget(threshold=1 * ureg.joule)]
        )
    )
    archive.workflow2 = workflow
    workflow.normalize(archive, logger)
    assert workflow.results.convergence[0].is_reached is None
    assert workflow.results.is_converged is None


def test_missing_final_force_value_remains_unknown(archive, logger):
    archive.data.outputs = [
        TrajectoryOutputs(step=10, total_forces=[TotalForce()]),
        TrajectoryOutputs(step=0, total_forces=[TotalForce(value=[[1, 0, 0]])]),
    ]
    results = GeometryOptimizationResults()
    results.normalize(archive, logger)
    assert results.final_force_maximum is None


def test_independent_energy_summary_and_source_step_count_are_preserved(
    archive, logger
):
    archive.data.outputs = [TrajectoryOutputs(step=step) for step in [10, 0, 5]]
    workflow = GeometryOptimization(
        results=GeometryOptimizationResults(n_steps=5, energies=[11, 1, 6, 8, 9, 10])
    )
    workflow.normalize(archive, logger)
    assert workflow.results.n_steps == 5
    np.testing.assert_array_equal(
        workflow.results.energies.magnitude, [11, 1, 6, 8, 9, 10]
    )
    assert 'steps' not in workflow.results.m_def.all_quantities
    assert [output.step for output in archive.data.outputs] == [10, 0, 5]
    assert workflow.results.final_energy_difference is None


def atomic_system(representative=False):
    return ModelSystem(
        is_representative=representative,
        positions=[[0, 0, 0]] * ureg.angstrom,
        lattice_vectors=np.eye(3) * 10 * ureg.angstrom,
        periodic_boundary_conditions=[False, False, False],
        particle_states=[AtomsState(chemical_symbol='He')],
    )


def test_default_representative_is_analyzed_in_first_normalization_pass(logger):
    archive = EntryArchive(
        metadata=EntryMetadata(), data=Simulation(model_system=[atomic_system()])
    )
    MetainfoNormalizer().normalize(archive, logger)
    assert archive.data.representative_system_index == 0
    assert archive.data.model_system[0].chemical_formula.hill == 'He'


def test_schema_honors_nonfinal_representative_and_reports_missing_hierarchy(
    logger, caplog
):
    selected, other = atomic_system(True), atomic_system()
    other.sub_systems = [ModelSystem(name='group', particle_indices=[0])]
    archive = EntryArchive(
        metadata=EntryMetadata(), data=Simulation(model_system=[selected, other])
    )
    MetainfoNormalizer().normalize(archive, logger)
    assert archive.data.representative_system_index == 0
    assert selected.is_representative and not other.is_representative
    assert not selected.sub_systems
    assert 'missing a hierarchy' in caplog.text


def test_missing_identity_is_diagnosed_without_schema_relocation(logger, caplog):
    source, representative = (
        atomic_system(),
        ModelSystem(is_representative=True, positions=[[1, 0, 0]] * ureg.angstrom),
    )
    archive = EntryArchive(
        metadata=EntryMetadata(), data=Simulation(model_system=[source, representative])
    )
    MetainfoNormalizer().normalize(archive, logger)
    assert source.particle_states and not representative.particle_states
    assert 'missing particle identity' in caplog.text


@pytest.mark.parametrize('value', [float('nan'), float('inf')])
def test_invalid_time_is_diagnosed_without_changing_links(value, logger, caplog):
    from nomad_simulations.schema_packages.utils.trajectory import (
        configuration_label,
        ordered_configurations,
    )

    system = ModelSystem(time=value, positions=[[0, 0, 0]])
    observation = TrajectoryOutputs(time=value, model_system_ref=system)
    other = TrajectoryOutputs(time=0)
    archive = EntryArchive(
        data=Simulation(model_system=[system], outputs=[observation, other])
    )
    system.normalize(archive, logger)
    observation.normalize(archive, logger)
    assert observation.model_system_ref is system
    assert ordered_configurations([observation, other]) == [observation, other]
    assert configuration_label(observation, 0) == 'Task 0'
    assert 'Invalid physical configuration time' in caplog.text
