import pytest
from nomad.datamodel.metainfo.workflow import Link

from nomad_simulations.schema_packages.general import ModelMethod, ModelSystem, Outputs
from nomad_simulations.schema_packages.model_system import Configuration
from nomad_simulations.schema_packages.workflow.elastic import Elastic
from nomad_simulations.schema_packages.workflow.general import (
    ParallelWorkflow,
    SerialWorkflow,
    SimulationWorkflow,
    SimulationWorkflowMethod,
    SimulationWorkflowResults,
    copy_links,
)
from nomad_simulations.schema_packages.workflow.phonon import Phonon
from nomad_simulations.schema_packages.workflow.single_point import SinglePoint


@pytest.fixture(scope='function')
def workflow():
    return SimulationWorkflow()


@pytest.fixture(scope='function')
def serial_workflow():
    return SerialWorkflow()


@pytest.fixture(scope='function')
def parallel_workflow():
    return ParallelWorkflow()


class TestSimulationWorklow:
    @pytest.mark.parametrize(
        'assigned, expected',
        [('Test workflow', 'Test workflow'), (None, 'SimulationWorkflow')],
    )
    def test_name(self, assigned, expected, logger, archive, workflow):
        workflow.name = assigned
        workflow.normalize(archive, logger)
        assert workflow.name == expected

    def test_inputs(self, logger, archive, workflow):
        archive.data.model_method = [ModelMethod(), ModelMethod()]
        archive.data.model_system = ModelSystem(configurations=[Configuration()])
        workflow.normalize(archive, logger)
        assert isinstance(workflow.method, SimulationWorkflowMethod)
        assert workflow.inputs[0].name == 'Input model'
        assert len(workflow.inputs) == 1
        assert workflow.method.initial_method == archive.data.model_method[0]
        assert (
            workflow.method.initial_system
            == archive.data.model_system.configurations[0]
        )

    def test_outputs(self, logger, archive, workflow):
        archive.data.outputs = [Outputs(), Outputs()]
        workflow.normalize(archive, logger)
        assert isinstance(workflow.results, SimulationWorkflowResults)
        assert len(workflow.outputs) == 1
        assert workflow.outputs[0].name == 'Workflow results'
        # assert workflow.results.final_outputs == archive.data.outputs[-1]

    @pytest.mark.parametrize(
        'times, linked',
        [
            ([(0, 1), (1, 2), (3, 4)], [(0, 1), (1, 2)]),
            (
                [(0, 1), (0, 2), (2, 3), (2, 4), (4, 5)],
                [(0, 2), (0, 3), (1, 2), (1, 3), (2, 4), (3, 4)],
            ),
            (
                [(0, 1), (0, 1), (0, 2), (3, 4), (4, 5)],
                [(0, 3), (1, 3), (2, 3), (3, 4)],
            ),
            (
                [(0, 1), (1, 2), (1, 3), (3, 4), (3, 5)],
                [(0, 1), (0, 2), (1, 3), (1, 4), (2, 3), (2, 4)],
            ),
            (
                [(4, 5), (0, 1), (2, 3), (1, 2), (2, 4)],
                [(0, 1), (1, 2), (1, 3), (2, 4), (3, 4)],
            ),
            pytest.param(
                [(0.0, 1.0), (None, 1.0)],
                [],
                id='untimed-output-kept-but-unlinked',
            ),
        ],
    )
    def test_tasks(self, logger, archive, workflow, times, linked):
        archive.data.model_method.append(ModelMethod())
        archive.data.outputs = [
            Outputs(wall_start=time[0], wall_end=time[1]) for time in times
        ]
        workflow.normalize(archive, logger)
        assert len(workflow.tasks) == len(times)
        for source, target in linked:
            assert workflow.tasks[source] in [
                inp.section for inp in workflow.tasks[target].inputs
            ]


class TestSerialWorkflow:
    n_outputs = 3

    def test_inputs_outputs(self, logger, archive, serial_workflow):
        archive.data.model_method = [ModelMethod()]
        archive.data.outputs = [Outputs() for _ in range(self.n_outputs)]
        serial_workflow.normalize(archive, logger)
        assert len(serial_workflow.inputs) == 1
        assert (
            serial_workflow.inputs[0].section.initial_method
            == archive.data.model_method[0]
        )
        assert len(serial_workflow.outputs) == 2
        assert serial_workflow.outputs[0].name == 'Workflow results'
        assert serial_workflow.outputs[1].name == 'Outputs'
        assert serial_workflow.outputs[1].section == archive.data.outputs[-1]

    def test_tasks(self, logger, archive, serial_workflow):
        archive.data.outputs = [Outputs() for _ in range(self.n_outputs)]
        serial_workflow.normalize(archive, logger)
        assert len(serial_workflow.tasks) == self.n_outputs
        for n in range(1, self.n_outputs):
            assert serial_workflow.tasks[n - 1] in [
                inp.section for inp in serial_workflow.tasks[n].inputs
            ]
        for inp in serial_workflow.inputs:
            assert inp.section in [i.section for i in serial_workflow.tasks[0].inputs]
        for out in serial_workflow.tasks[-1].outputs:
            assert out.section in [o.section for o in serial_workflow.outputs]


class TestParallelWorkflow:
    n_outputs = 3

    def test_inputs_outputs(self, logger, archive, parallel_workflow):
        archive.data.model_system = ModelSystem(configurations=[Configuration()])
        archive.data.outputs = [Outputs() for _ in range(self.n_outputs)]
        parallel_workflow.normalize(archive, logger)
        assert len(parallel_workflow.inputs) == 1
        assert (
            parallel_workflow.inputs[0].section.initial_system
            == archive.data.model_system.configurations[0]
        )
        assert len(parallel_workflow.outputs) == self.n_outputs + 1
        assert parallel_workflow.outputs[0].name == 'Workflow results'
        # assert (
        #     parallel_workflow.outputs[0].section.final_outputs
        #     == archive.data.outputs[-1]
        # )
        for n, output in enumerate(parallel_workflow.outputs[1:]):
            assert output.section == archive.data.outputs[n]

    def test_tasks(self, logger, archive, parallel_workflow):
        archive.data.outputs = [Outputs() for _ in range(self.n_outputs)]
        parallel_workflow.normalize(archive, logger)
        assert len(parallel_workflow.tasks) == self.n_outputs
        for task in parallel_workflow.tasks:
            for inp in task.inputs:
                assert inp.section in [i.section for i in parallel_workflow.inputs]
            for out in task.outputs:
                assert out.section in [o.section for o in parallel_workflow.outputs]


@pytest.mark.parametrize(
    'link_targets, existing_targets, expected_targets',
    [
        pytest.param([], [0], [], id='empty-links'),
        pytest.param([0, 1], [], [0, 1], id='empty-existing'),
        pytest.param([0, 1], [1, 0], [], id='all-present'),
        pytest.param([0, 1], [1], [0], id='partial-overlap'),
    ],
)
def test_copy_links(link_targets, existing_targets, expected_targets):
    """
    `copy_links` returns new `Link` instances, with the same `name` and `section`,
    for the links whose target is not yet in `existing`.
    """
    sections = [Outputs(), Outputs()]
    links = [Link(name=f'Link {i}', section=sections[i]) for i in link_targets]
    existing = [Link(section=sections[i]) for i in existing_targets]

    copies = copy_links(links, existing)

    assert [c.section for c in copies] == [sections[i] for i in expected_targets]
    assert [c.name for c in copies] == [f'Link {i}' for i in expected_targets]
    assert all(c is not link for c in copies for link in links)


def _single_point(archive):
    archive.data.outputs = [Outputs()]
    archive.data.model_method = [ModelMethod()]
    return SinglePoint()


def _serial(archive):
    archive.data.outputs = [Outputs() for _ in range(3)]
    return SerialWorkflow()


def _parallel(archive):
    archive.data.outputs = [Outputs() for _ in range(3)]
    return ParallelWorkflow()


def _phonon(archive):
    return Phonon(tasks=[SinglePoint(name='FC'), SinglePoint(), SinglePoint()])


def _elastic(archive):
    archive.data.outputs = [Outputs()]
    return Elastic(
        tasks=[
            SinglePoint(),
            SinglePoint(),
            SinglePoint(outputs=[Link(section=archive.data.outputs[0])]),
        ]
    )


@pytest.mark.parametrize(
    'make_workflow, n_normalize, n_links',
    # Links per section, `wf` the workflow and `tN` its tasks: `;` separates
    # sections, `|` inputs from outputs, `+` links, `-` none, `Nx` repeats.
    [
        # wf: model | results + Outputs; t0: model | Outputs
        pytest.param(_single_point, 1, 5, id='single-point'),
        # wf: model | results + Outputs; t0: model | Outputs;
        # 2x task t1-t2: Linked task | Outputs
        pytest.param(_serial, 1, 9, id='serial-3-outputs'),
        # wf: model | results + 3x Outputs; 3x task t0-t2: model | Outputs
        pytest.param(_parallel, 1, 11, id='parallel-3-outputs'),
        # wf: parameters | results; 2x task t0-t1: parameters | -;
        # t2: 2x Linked task | -
        pytest.param(_phonon, 1, 6, id='phonon-3-tasks'),
        # wf: model | results + output; 2x task t0-t1: model | -;
        # t2: 2x Linked task | output
        pytest.param(_elastic, 1, 8, id='elastic-3-tasks'),
        # same 5 links as single-point: the second run adds none
        pytest.param(_single_point, 2, 5, id='single-point-normalized-twice'),
        # wf: model | results; no tasks
        pytest.param(lambda archive: SerialWorkflow(), 1, 2, id='serial-no-outputs'),
    ],
)
def test_links_not_shared(logger, archive, make_workflow, n_normalize, n_links):
    """
    Every input and output list of a workflow and its tasks holds its own `Link`
    instances, each parented by the section whose list contains it.
    """
    workflow = make_workflow(archive)
    for _ in range(n_normalize):
        workflow.normalize(archive, logger)

    placed = [(workflow, link) for link in [*workflow.inputs, *workflow.outputs]]
    for task in workflow.tasks:
        placed.extend((task, link) for link in [*task.inputs, *task.outputs])

    assert len(placed) == n_links
    assert len({id(link) for _, link in placed}) == n_links
    assert all(link.m_parent is container for container, link in placed)
