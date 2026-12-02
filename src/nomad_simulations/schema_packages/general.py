from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from nomad.datamodel.datamodel import EntryArchive
    from structlog.stdlib import BoundLogger

import numpy as np
from nomad.config import config
from nomad.datamodel.data import Schema
from nomad.datamodel.metainfo.basesections import Activity, Entity
from nomad.metainfo import Quantity, SchemaPackage, Section, SubSection

from nomad_simulations.schema_packages.model_method import ModelMethod
from nomad_simulations.schema_packages.model_system import ModelSystem
from nomad_simulations.schema_packages.outputs import Outputs
from nomad_simulations.schema_packages.utils import get_composition, log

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

    representative_system_index = Quantity(
        type=np.int32,
        description="""
        The index of the "representative system" in the `model_system` list.
        """,
    )

    model_system = SubSection(sub_section=ModelSystem.m_def, repeats=True)

    model_method = SubSection(sub_section=ModelMethod.m_def, repeats=True)

    outputs = SubSection(sub_section=Outputs.m_def, repeats=True)

    def _set_system_branch_depth(
        self, system_parent: ModelSystem, branch_depth: int = 0
    ):
        for system_child in system_parent.sub_systems:
            system_child.branch_depth = branch_depth + 1
            self._set_system_branch_depth(
                system_parent=system_child, branch_depth=branch_depth + 1
            )

    @staticmethod
    def get_composition_formula(system: ModelSystem) -> str | None:
        """Return a supplied composition or count immediate child names.

        Unnamed children use branch labels. Leaves and systems whose children
        have neither names nor branch labels use resolved particle labels.
        """
        # Honor custom formulas
        if system.composition_formula is not None:
            return system.composition_formula

        formula = None
        subsystems = system.sub_systems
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
    def set_composition_formula(system_parent: ModelSystem) -> None:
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
            system_parent (ModelSystem): The upper-most level of the system hierarchy to consider.

        """
        system_parent.composition_formula = Simulation.get_composition_formula(
            system_parent
        )
        for child in system_parent.sub_systems:
            Simulation.set_composition_formula(system_parent=child)

    @log
    def _validate_and_set_representative_system(self) -> bool:
        """Select exactly one representative and report newly promoted selection.

        Behavior
        --------
        - Empty systems: log an error and return False.
        - One flag: honor it; warn if a supplied valid index disagrees.
        - Multiple flags: warn and retain the last flagged system.
        - No flags: honor a valid supplied index, including negative indexing;
          otherwise warn and select the last saved system.

        Side Effects
        ------------
        Sets one ``is_representative`` flag and canonicalizes
        ``representative_system_index`` to a nonnegative archive index.
        Logs invalid indices and ambiguous or conflicting selections.

        Returns
        -------
        bool
            True only if the selected system was not previously flagged.
            Parent-level normalization uses this signal to analyze a newly
            promoted representative when early selection has not run.

        Notes
        -----
        Every producer may choose a representative at any index. Selection
        does not reorder systems, infer identity, or relocate hierarchy data.
        Ordinary traversal prepares selection before structural analysis and
        downstream consumers. The method runs in O(n) over saved systems.
        """
        logger = self._validate_and_set_representative_system.__annotations__['logger']
        if not self.model_system:
            logger.error('No system information reported.')
            return False
        flagged = [
            i for i, system in enumerate(self.model_system) if system.is_representative
        ]
        previous = self.representative_system_index
        selected = None
        if previous is not None and -len(self.model_system) <= previous < len(
            self.model_system
        ):
            selected = int(previous) % len(self.model_system)
        elif previous is not None:
            logger.warning('Representative system index is outside the saved systems.')
        if len(flagged) == 1:
            if selected is not None and selected != flagged[0]:
                logger.warning(
                    'Representative index disagrees with the selected system; using its flag.'
                )
            selected = flagged[0]
        elif len(flagged) > 1:
            logger.warning(
                'Multiple representative systems found, one allowed. Keeping one selected system.'
            )
            selected = flagged[-1]
        elif selected is None:
            logger.warning(
                'No representative system selected; using the last saved system.'
            )
            selected = len(self.model_system) - 1
        promoted = not self.model_system[selected].is_representative
        for i, system in enumerate(self.model_system):
            system.is_representative = i == selected
        self.representative_system_index = selected
        return promoted

    def _validate_representative_components(self, logger: 'BoundLogger') -> None:
        """Report incomplete selected data without copying it from another frame."""
        if not self.model_system:
            return
        representative = self.model_system[self.representative_system_index]
        if representative.positions is None:
            logger.warning(
                'Representative system has no positions; structural analysis may be unavailable.'
            )
        if not representative.particle_states and representative.positions is not None:
            logger.warning(
                'Representative system is missing particle identity; particle-dependent analysis is unavailable.'
            )
        if (
            representative.particle_states
            and representative.positions is not None
            and len(representative.particle_states) != len(representative.positions)
        ):
            logger.error(
                'Representative particle identity count does not match positions.'
            )
        if not representative.sub_systems and any(
            system.sub_systems
            for system in self.model_system
            if system is not representative
        ):
            logger.warning(
                'Representative system is missing a hierarchy provided on another frame.'
            )

    # TODO enumerate normalization steps relevant to rep system in docstring
    def normalize(self, archive: 'EntryArchive', logger: 'BoundLogger') -> None:
        """

        Normalize the `Simulation` section:
        - Validate and set the representative system.
            - Certain normalization steps are only applied to the representative system to avoid redundancy.
            - The representative system is used to power some downstream tools.
            - The representative system should be the primary source of information for the user.

        Args:
            archive (EntryArchive): _description_
            logger (BoundLogger): _description_
        """
        super(Schema, self).normalize(archive, logger)

        # Validate that there is exactly one representative system and set the index
        if self._validate_and_set_representative_system(logger=logger):
            # A representative promoted by a direct/late parent call
            # still needs analysis. Ordinary recursive normalization prepares
            # selection early, so this does not repeat that analysis.
            self.model_system[self.representative_system_index].normalize(
                archive, logger
            )
        self._validate_representative_components(logger)

        # Setting up the `branch_depth` in the parent-child tree
        for system_parent in self.model_system:
            _ = system_parent.get_root_system()  # ensure no cycles in the tree
            system_parent.branch_depth = 0
            self.set_composition_formula(system_parent=system_parent)
            if len(system_parent.sub_systems) == 0:
                continue
            self._set_system_branch_depth(system_parent=system_parent)


m_package.__init_metainfo__()
