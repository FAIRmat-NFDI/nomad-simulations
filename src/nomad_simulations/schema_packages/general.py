from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from nomad.datamodel.datamodel import EntryArchive
    from structlog.stdlib import BoundLogger

from nomad.config import config
from nomad.datamodel.data import Schema
from nomad.datamodel.metainfo.basesections import Activity, Entity
from nomad.metainfo import Quantity, SchemaPackage, Section, SubSection

from nomad_simulations.schema_packages.model_method import ModelMethod
from nomad_simulations.schema_packages.model_system import (
    ModelSystem,
    SystemDefinition,
)
from nomad_simulations.schema_packages.outputs import Outputs
from nomad_simulations.schema_packages.utils import (
    fold_tree,
    get_composition,
    run_together,
)

from .common import SimulationTime

configuration = config.get_plugin_entry_point(
    'nomad_simulations.schema_packages:nomad_simulations_plugin'
)

m_package = SchemaPackage()


def set_not_normalized(func: 'Callable'):
    """
    Decorator to set the section as not normalized.
    Typically decorates the section initializer.
    """

    def wrapper(self, *args, **kwargs) -> None:
        func(self, *args, **kwargs)
        self._is_normalized = False

    return wrapper


def check_normalized(func: 'Callable'):
    """
    Decorator to check if the section is already normalized.
    Typically decorates the section normalizer.
    """

    def wrapper(self, archive: 'EntryArchive', logger: 'BoundLogger') -> None:
        if self._is_normalized:
            return None
        func(self, archive, logger)
        self._is_normalized = True

    return wrapper


class Program(Entity):
    """
    A base section used to specify a well-defined program used for computation.

    Synonyms:
     - code
     - software
    """

    name = Quantity(
        type=str,
        description="""
        The name of the program.
        """,
    )

    version = Quantity(
        type=str,
        description="""
        The version label of the program.
        """,
    )

    link = Quantity(
        type=str,
        description="""
        Website link to the program in published information.
        """,
    )

    version_internal = Quantity(
        type=str,
        description="""
        Specifies a program version tag used internally for development purposes.
        Any kind of tagging system is supported, including git commit hashes.
        """,
    )

    subroutine_name_internal = Quantity(
        type=str,
        description="""
        Specifies the name of the subroutine of the program at large.
        This only applies when the routine produced (almost) all of the output,
        so the naming is representative. This naming is mostly meant for users
        who are familiar with the program's structure.
        """,
    )

    compilation_host = Quantity(
        type=str,
        description="""
        Specifies the host on which the program was compiled.
        """,
    )

    compiler_name = Quantity(
        type=str,
        description="""
        Name of the compiler that was used to compile the program code.
        """,
    )

    compiler_version = Quantity(
        type=str,
        description="""
        Version of the compiler that was used to compile the program code.
        """,
    )

    warnings = Quantity(
        type=str,
        shape=['*'],
        description="""
        Warnings emitted by the code.
        """,
    )


class BaseSimulation(Activity, SimulationTime):
    """
    A computational simulation that produces output data from a given input model system
    and input methodological parameters.

    Synonyms:
        - computation
        - calculation
    """

    m_def = Section(
        links=['https://liusemweb.github.io/mdo/core/1.1/index.html#Calculation']
    )

    finished_without_errors = Quantity(
        type=bool,
        description="""
        Indicates whether this code run terminated without error (true),
        or if it exited with an error code unequal to zero (false).
        """,
    )

    program = SubSection(sub_section=Program.m_def, repeats=False)


class Simulation(BaseSimulation, Schema):
    """
    A `Simulation` is a computational calculation that produces output data from a given input model system
    and input (model) methodological parameters. The output properties obtained from the simulation are stored
    in a list under `outputs`.

    Each sub-section of `Simulation` is defined in their corresponding modules: `model_system.py`, `model_method.py`,
    and `outputs.py`.

    The basic entry data for a `Simulation`, known as `SinglePoint` workflow, contains all the self-consistent (SCF) steps
    performed to converge the calculation, i.e., we do not split each SCF step in its own entry but rather group them in a general one.

    Synonyms:
        - calculation
        - computation
    """

    model_system = SubSection(sub_section=ModelSystem.m_def)

    model_method = SubSection(sub_section=ModelMethod.m_def, repeats=True)

    outputs = SubSection(sub_section=Outputs.m_def, repeats=True)

    @staticmethod
    def _branch_depth_rule(
        system: SystemDefinition, set_children_depths: list['Callable[[int], None]']
    ) -> 'Callable[[int], None]':
        """
        `fold_tree` rule for `branch_depth`. The depth comes from the parent, so the
        rule returns a function that sets the depth of `system` and passes it on to the
        children, increased by one.
        """

        def set_depth(depth: int) -> None:
            system.branch_depth = depth
            for set_child_depth in set_children_depths:
                set_child_depth(depth + 1)

        return set_depth

    @staticmethod
    def _composition_formula_rule(system: SystemDefinition, _children: list) -> None:
        """
        `fold_tree` rule for `composition_formula`. The formula of a node reads only the
        node and the names of its children, not the children's results.
        """
        system.composition_formula = Simulation.get_composition_formula(system)

    def _set_system_branch_depth(
        self, system_parent: SystemDefinition, branch_depth: int = 0
    ):
        for system_child in system_parent.get_sub_systems():
            fold_tree(self._branch_depth_rule, system_child)(branch_depth + 1)

    @staticmethod
    def get_composition_formula(system: SystemDefinition) -> str | None:
        """Return a supplied composition or count immediate child names.

        Unnamed children use branch labels. Leaves and systems whose children
        have neither names nor branch labels use resolved particle labels.
        """
        # Honor custom formulas
        if system.composition_formula is not None:
            return system.composition_formula

        formula = None
        subsystems = system.get_sub_systems()
        # Count immediate children by name, falling back to branch labels.
        if subsystems:
            children_names = [
                child.name or child.branch_label or 'Unknown' for child in subsystems
            ]
            children_names = (
                children_names
                if not all([name == 'Unknown' for name in children_names])
                else []
            )
            formula = get_composition(children_names=children_names)

        # Leaf node or no child has a name/branch label.
        if not formula:
            if system.particle_indices is None and not system.is_root_system():
                return None

            names = (
                system.get_symbols()
            )  # already slices from root via particle_indices
            formula = get_composition(children_names=names) if names else None

        return formula

    @staticmethod
    def set_composition_formula(system_parent: SystemDefinition) -> None:
        """
        Determine and set the composition_formula for `system_parent` and all descendants.

        Rules
        -----
        - Never overwrite a pre-set custom composition_formula (only set when None).
        - Internal nodes (with children):
            * Count immediate child names, falling back to branch labels for
              unnamed children and 'Unknown' when both are absent.
            * Keep group layers explicit; do not flatten their descendants.
            * If all children lack names and branch labels, use particle labels.
        - Leaves (no children):
            * Uses particle labels.
            * If particle_indices or symbols are missing → leave as None.

        Args:
        ----
            system_parent (SystemDefinition): The upper-most level of the system hierarchy to consider.

        """
        fold_tree(Simulation._composition_formula_rule, system_parent)

    # TODO enumerate normalization steps relevant to rep system in docstring
    def normalize(self, archive: 'EntryArchive', logger: 'BoundLogger') -> None:
        """

        Normalize the `Simulation` section:
        - Set the `branch_depth` and `composition_formula` of every system definition tree.

        Args:
            archive (EntryArchive): _description_
            logger (BoundLogger): _description_
        """
        super(Schema, self).normalize(archive, logger)

        # Set `composition_formula` and `branch_depth` of each tree in one traversal
        if self.model_system is None:
            return
        for system_parent in self.model_system.system_definitions:
            _ = system_parent.get_root_system()  # ensure no cycles in the tree
            _, set_depth = fold_tree(
                run_together(self._composition_formula_rule, self._branch_depth_rule),
                system_parent,
            )
            set_depth(0)


m_package.__init_metainfo__()
