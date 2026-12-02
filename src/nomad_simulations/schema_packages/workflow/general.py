from functools import cache

import numpy as np
import pint
from nomad.datamodel import ArchiveSection, EntryArchive
from nomad.datamodel.metainfo.workflow import Link, Task, TaskReference, Workflow
from nomad.metainfo import MEnum, Quantity, SchemaPackage, SubSection
from nomad.units import ureg
from structlog.stdlib import BoundLogger

from nomad_simulations.schema_packages.data_types import positive_float
from nomad_simulations.schema_packages.model_method import ModelMethod
from nomad_simulations.schema_packages.model_system import ModelSystem
from nomad_simulations.schema_packages.properties import ElectronicDensityOfStates
from nomad_simulations.schema_packages.utils import log
from nomad_simulations.schema_packages.utils.trajectory import ordered_configurations
from nomad_simulations.schema_packages.workflow.trajectory import (
    FreeEnergyCalculations,
    Pressures,
    RadiiOfGyration,
    Temperatures,
)

# TODO make this a function to check required number of tasks
INCORRECT_N_TASKS = 'Incorrect number of tasks found.'

m_package = SchemaPackage()


class SimulationTask(Task):
    pass


class WorkflowConvergenceTarget(ArchiveSection):
    """
    Base section for defining convergence targets.
    It handles all convergence checking logic based on `threshold_type`.

    Convergence targets can be used in multiple contexts:
    - SCF iterations: Checking electronic structure convergence
    - Nested workflows (e.g., geometry optimization): Convergence at the outer loop level or SCF convergence within each step

    Use inheritance to define specific physical properties (e.g., energy, force).
    This is most relevant when defining the appropriate units.
    """

    threshold = Quantity(
        type=positive_float(),
        flexible_unit=True,
        description="""
        Convergence threshold. Must be non-negative.
        When threshold_type is 'relative', must be dimensionless.
        When threshold_type is 'absolute', 'maximum', or 'rms', must have physical units.
        Child classes override this to add convergence path annotations.
        """,
    )

    threshold_type = Quantity(
        type=MEnum('absolute', 'relative', 'maximum', 'rms'),
        description=r"""Specifies the mathematical method used to evaluate convergence between successive iterations. Supported methods include:

| Name | Description |
| --------- | -------------------------------- |
| `'absolute'` | Difference in absolute terms between two subsequent iterations (e.g., \|E(n) - E(n-1)\|). Most common for energy convergence. |
| `'relative'` | Difference as a fraction of the total property value (e.g., \|E(n) - E(n-1)\|/\|E(n)\|). Useful when the magnitude of the property varies widely across systems. |
| `'maximum'` | Maximum absolute difference across the whole quantity data (e.g., max(\|\|F_i(n) - F_i(n-1)\|\|) for forces). Suitable for vector quantities like forces or stress tensor elements. |
| `'rms'` | Root mean square of the dataset as a whole (e.g., sqrt(sum(\|\|F_i(n) - F_i(n-1)\|\|²)/N)). Provides a statistical measure of overall convergence for multi-component properties. |

Note: 'relative' requires dimensionless threshold; other types require physical units matching the property.

The mode used affects both convergence behavior and computational efficiency. Different codes may default to different comparison modes for the same physical property.
        """,
    )

    relative_zero_epsilon = 1e-15

    def _convert_to_pint(self) -> None:
        """Convert threshold to Pint Quantity if it's a raw number or list of numbers."""
        if type(self.threshold) in (int, float, list, np.ndarray):
            self.threshold = self.threshold * ureg.dimensionless

    @staticmethod
    def _is_scalar_pint(value) -> bool:
        """
        Check if a Pint Quantity contains a scalar value or an array.

        Args:
            value: The value to check (expected to be a Pint Quantity)

        Returns:
            True if scalar Pint Quantity, False if array Pint Quantity
        """
        return (
            np.isscalar(value.magnitude)
            if hasattr(value, 'magnitude')
            else np.isscalar(value)
        )

    def _convergence_paths(self) -> list[str]:
        """
        Ordered path(s) to the measured residual, tried in order (fallback).

        Default: read the class-level `convergence` annotation on the `threshold`
        Quantity. Child classes may override to source the path(s) elsewhere,
        e.g. from an instance-level selector such as `DensityConvergenceTarget.type`.
        """
        threshold_quantity = self.m_def.all_quantities.get('threshold')
        annotation = (
            threshold_quantity.m_get_annotation('convergence')
            if threshold_quantity
            else None
        )
        if not annotation:
            return []
        if 'paths' in annotation:
            return (
                list(annotation['paths'])
                if isinstance(annotation['paths'], list)
                else [annotation['paths']]
            )
        return [annotation['path']] if 'path' in annotation else []

    def _expected_unit(self) -> str | None:
        """
        The unit the `threshold` is expected to carry, used for validation only.

        Default: read the class-level `expected_unit` annotation. Child classes
        may override to resolve it dynamically, e.g. from an instance-level selector
        such as `DensityConvergenceTarget.type`.
        """
        threshold_quantity = self.m_def.all_quantities.get('threshold')
        return (
            threshold_quantity.m_get_annotation('expected_unit')
            if threshold_quantity
            else None
        )

    def _get_convergence_value(
        self,
        archive_or_task: EntryArchive | SimulationTask,
        logger: BoundLogger,
        relative_output: ArchiveSection | None = None,
    ):
        """
        Extract the value to check for convergence from the archive / task.

        Uses the path(s) defined in the `a_convergence` annotation on the threshold
        Quantity to locate convergence data. Supports fallback paths - if the first
        path returns None, tries subsequent paths.

        Annotation format:
        - Single path: `a_convergence={'path': '@.scf_steps.delta_energies_total'}`
        - Fallback paths: `a_convergence={'paths': ['workflow2.results.X', '@.scf_steps.X']}`

        Path notation (JMESPath-inspired, uses `getattr()` for navigation):
        - `@.scf_steps.delta_energies_total` - Relative to `archive.data.outputs[-1]` (last output)
                                               or `task.outputs[-1].section`
        - `workflow2.results.X` or `archive.X` - Absolute from archive root

        The `@` prefix follows JMESPath convention where `@` represents the current node.
        All paths must have an explicit prefix (`@.`, `workflow2.`, or `archive.`).
        Uses direct attribute access via `getattr()` to preserve Pint Quantity units.

        Returns:
            The value to check as a Pint Quantity (with units),
            or None if the value cannot be determined.
        """
        paths = self._convergence_paths()
        if not paths:
            logger.warning(
                f'No convergence path for {self.__class__.__name__}',
                data={'class': self.__class__.__name__},
            )
            return None

        # Try each path in order (fallback logic)
        for path in paths:
            value = self._resolve_path(
                archive_or_task, path, logger, relative_output=relative_output
            )
            if value is not None:
                # Handle arrays: for 'absolute' threshold_type, extract last iteration value
                # For 'rms' and 'maximum', keep full array for aggregation
                conv_type = self.threshold_type or 'absolute'
                if not self._is_scalar_pint(value):
                    return value if conv_type in ('rms', 'maximum') else value[-1]
                return value

        # All paths failed
        logger.debug(
            'All convergence paths resolved to None',
            data={'paths': paths, 'class': self.__class__.__name__},
        )
        return None

    def _resolve_relative_root(
        self, archive_or_task: EntryArchive | SimulationTask
    ) -> ArchiveSection | None:
        """
        Return the root section for relative paths (those starting with '@.').

        For archives, this is the last output in `archive.data.outputs`.
        For tasks, this is the last linked output.

        Args:
            archive_or_task: The archive or task to resolve

        Returns:
            The root section for relative paths, or None
        """
        if isinstance(archive_or_task, EntryArchive):
            archive = archive_or_task
            if archive.data and archive.data.outputs:
                return archive.data.outputs[-1]
        elif isinstance(archive_or_task, SimulationTask):
            task = archive_or_task
            if task.outputs:
                return task.outputs[-1].section
        return None

    def _resolve_path(
        self,
        archive_or_task: EntryArchive | SimulationTask,
        path: str,
        logger: BoundLogger,
        relative_output: ArchiveSection | None = None,
    ):
        """
        Resolve a single path in the archive/task.

        Paths are dot-notation strings with required prefixes (JMESPath-inspired):
        - `@.scf_steps.X` - Relative to `archive.data.outputs[-1]` or `task.outputs[-1].section`
        - `workflow2.X` or `archive.X` - Absolute from archive root

        The `@` prefix follows JMESPath convention where `@` represents the current node.
        All paths must have an explicit prefix.

        Args:
            archive_or_task: The archive or task to search
            path: Dot-notation path string with required prefix
            logger: Logger instance

        Returns:
            The value at the path, or None if not found
        """
        try:
            # Determine starting point based on path prefix
            if path.startswith('@.'):
                # Explicit relative path (JMESPath-inspired current node)
                root = (
                    relative_output
                    if relative_output is not None
                    else self._resolve_relative_root(archive_or_task)
                )
                if root is None:
                    return None
                path_parts = path[2:].split('.')  # Strip '@.' prefix
            elif path.startswith('workflow2.') or path.startswith('archive.'):
                # Absolute path from archive root
                root = archive_or_task.m_root()
                path_parts = path.split('.')
                if path_parts[0] == 'archive':
                    path_parts = path_parts[1:]
            else:
                # No valid prefix - path must be explicit
                logger.warning(
                    f'Convergence path missing required prefix (@., workflow2., or archive.): {path}',
                    data={'path': path, 'class': self.__class__.__name__},
                )
                return None

            # Navigate the path
            value = root
            for part in path_parts:
                value = getattr(value, part, None)
                if value is None:
                    return None

            return value

        except Exception as e:
            logger.debug(
                'Failed to resolve path',
                data={'path': path, 'error': str(e), 'class': self.__class__.__name__},
            )
            return None

    def _validate_threshold_type(self, logger: BoundLogger) -> bool:
        """
        Validate that threshold_type is appropriate for the current threshold configuration.

        Validates bidirectional unit requirements:
        - threshold_type='relative': threshold MUST be dimensionless
        - threshold_type in ('absolute', 'maximum', 'rms'): threshold MUST have physical units

        Note: Child class threshold Quantities use flexible_unit=True to preserve runtime units via
        use_full_storage mode. MEnum validation already ensures threshold_type is in the allowed set.

        Args:
            logger: Logger for reporting validation errors

        Returns:
            True if validation passes, False otherwise
        """
        units_required: bool = self.threshold_type != 'relative'
        expected_unit = self._expected_unit()
        has_units: bool = hasattr(self.threshold, 'units') and (
            not self.threshold.dimensionless or expected_unit == 'dimensionless'
        )

        if units_required and has_units:
            return True
        elif not units_required and not has_units:
            return True
        else:
            logger.error(
                'Convergence type requires different threshold units than provided',
                threshold_type=self.threshold_type,
                requires_physical_units=units_required,
                has_physical_units=has_units,
                threshold=self.threshold,
                class_name=self.__class__.__name__,
            )
            return False

    def _check_absolute(self, value, logger: BoundLogger) -> bool | None:
        """Check absolute convergence: |value| < threshold"""
        if self.threshold is None:
            return None
        try:
            if hasattr(value, 'magnitude'):
                return bool(abs(value) <= self.threshold)
            else:
                return bool(abs(value) <= self.threshold.magnitude)
        except (pint.DimensionalityError, ValueError) as e:
            logger.error(
                'Unit mismatch or comparison error',
                class_name=self.__class__.__name__,
                error=str(e),
            )
            return None

    def _check_relative(self, value, reference, logger: BoundLogger) -> bool | None:
        """Check relative convergence: |value|/|reference| < threshold"""
        if self.threshold is None:
            return None
        try:
            ref_epsilon = self.relative_zero_epsilon * reference.units
            if abs(reference) < ref_epsilon:
                val_epsilon = self.relative_zero_epsilon * value.units
                if abs(value) < val_epsilon:
                    return True
                return None

            relative_change = abs(value / reference)
            threshold_value = (
                self.threshold.magnitude
                if hasattr(self.threshold, 'magnitude')
                else self.threshold
            )
            return bool(relative_change < threshold_value)
        except (pint.DimensionalityError, ValueError) as e:
            logger.error(
                'Unit mismatch or comparison error',
                class_name=self.__class__.__name__,
                error=str(e),
            )
            return None

    def _check_maximum(self, values, logger: BoundLogger) -> bool | None:
        """Check maximum convergence: max(|values|) < threshold"""
        if self.threshold is None:
            return None
        try:
            if isinstance(values, list):
                if len(values) > 0 and hasattr(values[0], 'magnitude'):
                    magnitudes = [v.magnitude for v in values]
                    units = values[0].units
                    values = np.array(magnitudes) * units
                else:
                    values = np.array(values)

            max_value = np.max(np.abs(values))

            if hasattr(max_value, 'magnitude'):
                return bool(max_value < self.threshold)
            else:
                return bool(max_value < self.threshold.magnitude)
        except (pint.DimensionalityError, ValueError, TypeError) as e:
            logger.error(
                'Unit mismatch or comparison error',
                class_name=self.__class__.__name__,
                error=str(e),
            )
            return None

    def _check_rms(self, values, logger: BoundLogger) -> bool | None:
        """Check RMS convergence: sqrt(mean(values²)) < threshold"""
        if self.threshold is None:
            return None
        try:
            if isinstance(values, list):
                if len(values) > 0 and hasattr(values[0], 'magnitude'):
                    magnitudes = [v.magnitude for v in values]
                    units = values[0].units
                    values = np.array(magnitudes) * units
                else:
                    values = np.array(values)

            rms_value = np.sqrt(np.mean(values**2))

            if hasattr(rms_value, 'magnitude'):
                return bool(rms_value < self.threshold)
            else:
                return bool(rms_value < self.threshold.magnitude)
        except (pint.DimensionalityError, ValueError, TypeError) as e:
            logger.error(
                'Unit mismatch or comparison error',
                class_name=self.__class__.__name__,
                error=str(e),
            )
            return None

    def _preprocess_convergence_value(
        self, value, logger: BoundLogger
    ) -> np.ndarray | pint.Quantity | None:
        """
        Preprocess convergence value before comparison.

        IMPORTANT: Override in child classes to transform multi-dimensional data.

        Args:
            value: The raw convergence value from _get_convergence_value()
            logger: Logger for reporting issues

        Returns:
            Preprocessed value ready for comparison
        """
        return value

    def normalize(
        self,
        archive_or_task: EntryArchive | SimulationTask,
        logger: BoundLogger,
        relative_output: ArchiveSection | None = None,
    ) -> bool | None:
        """
        Check if convergence criterion is met.

        Mutation: convert threshold to Pint Quantity (idempotent).

        Returns:
            True if converged, False if not, None if cannot be determined.
        """
        if isinstance(archive_or_task, EntryArchive) and not archive_or_task.data:
            return None

        self._convert_to_pint()

        try:
            value = self._get_convergence_value(
                archive_or_task, logger, relative_output=relative_output
            )
            if value is None:
                return None

            value = self._preprocess_convergence_value(value, logger)
            if value is None:
                return None

            # Validate threshold_type configuration
            if not self._validate_threshold_type(logger):
                return None

            conv_type = self.threshold_type or 'absolute'

            # Handle scalar vs array values using Pint-aware detection
            if self._is_scalar_pint(value):
                # Scalar value - use absolute or relative
                if conv_type == 'absolute':
                    return self._check_absolute(value, logger)
                elif conv_type == 'relative':
                    # For relative, child class should provide reference
                    logger.warning(
                        f'Relative convergence requires reference value in '
                        f'{self.__class__.__name__}'
                    )
                    return None
                else:
                    return self._check_absolute(value, logger)

            else:
                # Array value - can use maximum or rms
                if conv_type == 'maximum':
                    return self._check_maximum(value, logger)
                elif conv_type == 'rms':
                    return self._check_rms(value, logger)
                elif conv_type == 'absolute':
                    # For array, treat as maximum
                    return self._check_maximum(value, logger)
                else:
                    return self._check_maximum(value, logger)

        except Exception as e:
            logger.debug(
                f'Could not check convergence for {self.__class__.__name__}: {e}'
            )
        return None


class EnergyConvergenceTarget(WorkflowConvergenceTarget):
    """Convergence target for total energy differences."""

    threshold = WorkflowConvergenceTarget.threshold.m_copy(deep=True)
    threshold.m_annotations['expected_unit'] = 'joule'
    threshold.m_annotations['convergence'] = {
        'path': '@.scf_steps.delta_energies_total'
    }


class ForceConvergenceTarget(WorkflowConvergenceTarget):
    """
    Convergence target for atomic forces.

    Note: Force convergence uses vector norms. If force data has shape [n_atoms, 3],
    the L2 norm is computed per atom before applying the threshold comparison.
    """

    threshold = WorkflowConvergenceTarget.threshold.m_copy(deep=True)
    threshold.m_annotations['expected_unit'] = 'newton'
    threshold.m_annotations['convergence'] = {
        'paths': [
            'workflow2.results.final_force_maximum',
            '@.scf_steps.delta_force_abs',
        ]
    }

    def _preprocess_convergence_value(
        self, value, logger: BoundLogger
    ) -> np.ndarray | pint.Quantity | None:
        """
        Compute force norms from force vectors.

        Transforms [n_atoms, 3] force vectors to [n_atoms] force magnitudes
        using L2 norm: ||F_i|| = sqrt(F_x^2 + F_y^2 + F_z^2).

        Args:
            value: Force data, either scalar or array with shape [n_atoms, 3]
            logger: Logger for reporting issues

        Returns:
            Scalar or [n_atoms] array of force magnitudes
        """
        if value is None:
            return None

        if hasattr(value, 'shape') and len(value.shape) == 2 and value.shape[1] == 3:
            return np.sqrt((value**2).sum(axis=1))

        return value


class PotentialConvergenceTarget(WorkflowConvergenceTarget):
    """Convergence target for potential energy differences."""

    threshold = WorkflowConvergenceTarget.threshold.m_copy(deep=True)
    threshold.m_annotations['expected_unit'] = 'joule'
    threshold.m_annotations['convergence'] = {'path': '@.scf_steps.delta_potential_rms'}


# The SCF electron-density residual is reported in physically incommensurable ways
# across codes (integrated charge, charge density, per-electron fraction, density-matrix
# element norm; see issue #452), so a single fixed-unit quantity cannot represent it.
# `DensityConvergenceTarget.type` names which one; each value maps 1:1 to a static
# `SCFSteps.delta_<type>` quantity, from which the path and expected unit are derived
# (so `SCFSteps` stays the single source of truth for units).
DENSITY_CONVERGENCE_TYPES = (
    'charge_abs',
    'charge_density_rms',
    'charge_relative',
    'density_matrix_rms',
    'density_matrix_max',
)


@cache
def _density_scf_quantity(type_name: str):
    """
    The static `SCFSteps.delta_<type>` quantity a density convergence `type` refers to.
    Cached: the mapping is a fixed handful of type names, and this is hit once per
    `DensityConvergenceTarget.normalize`.
    """
    from nomad_simulations.schema_packages.outputs import SCFSteps

    return SCFSteps.m_def.all_quantities[f'delta_{type_name}']


class DensityConvergenceTarget(WorkflowConvergenceTarget):
    """
    Convergence target for the SCF electron-density residual.

    Codes report this residual in incommensurable ways, so `type` selects which
    `scf_steps` field is read; its expected unit is read off that field. The norm
    rides on `threshold_type` and the threshold unit on the `flexible_unit`
    `threshold`.
    """

    # Re-declare `threshold` (no annotations) so it stays visible in the generated
    # docs/metainfo table for this target, matching the sibling targets. The expected
    # unit and convergence path are resolved via `_expected_unit`/`_convergence_paths`.
    threshold = WorkflowConvergenceTarget.threshold.m_copy(deep=True)

    type = Quantity(
        type=MEnum(*DENSITY_CONVERGENCE_TYPES),
        description="""
        Which density-convergence residual this target tracks. Selects the
        `scf_steps.delta_<type>` quantity read for the check (and thereby its
        expected unit).
        """,
    )

    def _scf_quantity(self):
        # The static `SCFSteps` quantity this target references (cached module-level);
        # its definition is the single source of truth for the expected unit.
        return _density_scf_quantity(self.type) if self.type else None

    def _expected_unit(self) -> str | None:
        quantity = self._scf_quantity()
        return str(quantity.unit) if quantity is not None else None

    def _convergence_paths(self) -> list[str]:
        return [f'@.scf_steps.delta_{self.type}'] if self.type else []


class WavefunctionConvergenceTarget(WorkflowConvergenceTarget):
    """Convergence target for wavefunction coefficient differences."""

    threshold = WorkflowConvergenceTarget.threshold.m_copy(deep=True)
    threshold.m_annotations['expected_unit'] = 'dimensionless'
    threshold.m_annotations['convergence'] = {
        'path': '@.scf_steps.delta_wavefunction_rms'
    }


class SimulationWorkflowModel(ArchiveSection):
    """
    Base class for simulation workflow model sub-section definition.
    """

    _label = 'Input model'

    initial_system = Quantity(
        type=ModelSystem,
        description="""
        Reference to the input model_system.
        """,
    )

    initial_method = Quantity(
        type=ModelMethod,
        description="""
        Reference to the input model_method.
        """,
    )

    convergence_targets = SubSection(
        sub_section=WorkflowConvergenceTarget.m_def, repeats=True
    )

    def normalize(self, archive: EntryArchive, logger: BoundLogger) -> None:
        if not archive.data:
            return

        # set references to initial system and method
        if not self.initial_system and archive.data.model_system:
            self.initial_system = archive.data.model_system[0]
        if not self.initial_method and archive.data.model_method:
            self.initial_method = archive.data.model_method[0]


# Backwards-compatible alias used across workflows/tests.
class SimulationWorkflowMethod(SimulationWorkflowModel):
    pass


class WorkflowConvergenceResults(ArchiveSection):
    """
    Results of workflow convergence checks.

    This class allows for flexible convergence result reporting, especially useful
    in nested workflow hierarchies where convergence results may need to be
    aggregated from multiple sources or represent composite convergence criteria.

    For simple cases, convergence targets can use their built-in `is_reached` field.
    For complex cases (e.g., nested workflows), use this class to reference targets
    and provide aggregated results.
    """

    convergence_target_ref = Quantity(
        type=WorkflowConvergenceTarget,
        description="""
        Reference to the workflow convergence target that this result corresponds to.
        """,
    )

    is_reached = Quantity(
        type=bool,
        description="""
        Indicates whether this convergence target was reached (True) or not (False).
        """,
    )


class SimulationWorkflowResults(ArchiveSection):
    """
    Base class for simulation workflow results sub-section definition.
    """

    _label = 'Workflow results'

    finished_normally = Quantity(
        type=bool,
        shape=[],
        description="""
        Indicates if calculation terminated normally.
        """,
    )

    is_converged = Quantity(
        type=bool,
        description="""
        Represents if the convergence targets have been reached (True) or not (False).
        """,
    )

    convergence = SubSection(
        sub_section=WorkflowConvergenceResults.m_def,
        repeats=True,
        description="""
        Convergence results for workflows.
        Each result references a convergence target and stores its reached status.
        """,
    )

    def get_convergence_value(
        self,
        property_name: str,
        threshold_type: str,
        archive: 'EntryArchive',
        logger: 'BoundLogger',
    ) -> Quantity | None:
        """
        Extract convergence value for checking against convergence targets.

        This method provides a standardized interface for convergence targets to
        retrieve convergence values without needing to know the internal archive
        structure. Subclasses override this to implement workflow-specific logic.

        The default implementation handles SCF-based workflows by extracting values
        from scf_steps in the last output.

        Args:
            property_name: Physical property to check ('energy', 'force', 'density',
                'potential', 'wavefunction')
            threshold_type: How to compute convergence ('absolute', 'relative',
                'maximum', 'rms')
            archive: Entry archive for data access
            logger: For logging warnings

        Returns:
            Convergence value ready for threshold comparison, or None if unavailable.

        Example:
            >>> # In WorkflowConvergenceTarget.normalize()
            >>> value = archive.workflow2.results.get_convergence_value(
            ...     'energy', 'relative', archive, logger
            ... )
            >>> if value is not None:
            ...     is_converged = value < self.threshold
        """
        # Default implementation returns None
        # Subclasses override for workflow-specific logic
        return None


class SimulationTaskReference(TaskReference, SimulationTask):
    pass


class SimulationWorkflow(Workflow, SimulationTask):
    """
    Base class for simulation workflows.

    It contains sub-sections model and results which are included in inputs and
    outputs, respectively.
    """

    _task_label = 'Task'

    method = SubSection(sub_section=SimulationWorkflowMethod.m_def)

    results = SubSection(sub_section=SimulationWorkflowResults.m_def)

    @log
    def map_inputs(self, archive: EntryArchive, logger: BoundLogger) -> None:
        if not self.method:
            self.method = SimulationWorkflowMethod()

        if self.method in [inp.section for inp in self.inputs]:
            return

        logger = self.map_inputs.__annotations__['logger']
        self.method.normalize(archive, logger)
        # add method to inputs
        self.inputs.append(Link(name=self.method._label, section=self.method))

    @log
    def map_outputs(self, archive: EntryArchive, logger: BoundLogger) -> None:
        if not self.results:
            self.results = SimulationWorkflowResults()

        if self.results in [out.section for out in self.outputs]:
            return

        logger = self.map_outputs.__annotations__['logger']
        self.results.normalize(archive, logger)
        # add results to outputs
        self.outputs.append(Link(name=self.results._label, section=self.results))

    @log
    def map_tasks(self, archive: EntryArchive) -> None:
        """
        Generate tasks from archive data outputs. Tasks are ordered and linked based
        on the execution time of the calculation corresponding to the output.
        """
        # do not overwrite assigned tasks
        if self.tasks:
            return

        if not archive.data or not archive.data.outputs:
            return

        # do not overwrite if tasks are set but give out a warning that it maybe
        # inconsistent with the outputs
        logger = self.map_tasks.__annotations__['logger']
        if self.tasks:
            logger.warning('Tasks are predefined and will not generate from outputs.')
            return

        outputs = self._ordered_outputs(archive.data.outputs)
        tasks = []
        parent_n = 0
        root_n = 0
        for n, output in enumerate(outputs):
            task = SimulationTask(
                name=f'{self._task_label} {n}',
                outputs=[Link(name='Outputs', section=output)],
            )
            tasks.append(task)
            parent_n, root_n = self._link_generated_task(
                task, output, outputs, tasks, n, parent_n, root_n
            )

        self.tasks.extend(tasks)

    def _ordered_outputs(self, outputs) -> list:
        return self._sort_outputs_by_wall_start(outputs)

    def _link_generated_task(self, *args) -> tuple[int, int]:
        """Generic workflows may infer a branching graph from execution timing."""
        return self._link_task_by_timing(*args)

    def _convergence_output(self, archive: EntryArchive):
        """Optional physical-output context for relative convergence paths."""
        return None

    @staticmethod
    def _sort_outputs_by_wall_start(outputs) -> list:
        """
        Order outputs by start time, keeping untimed outputs at the end.

        Using ``0`` as the fallback for a missing ``wall_start`` would make Python
        compare an integer with a datetime when an archive contains both timed and
        untimed outputs; the leading ``x.wall_start is None`` key avoids that by
        grouping the untimed outputs together at the end.
        """
        return sorted(outputs, key=lambda x: (x.wall_start is None, x.wall_start or 0))

    def _link_task_by_timing(
        self,
        task: SimulationTask,
        output,
        outputs: list,
        tasks: list['SimulationTask'],
        n: int,
        parent_n: int,
        root_n: int,
    ) -> tuple[int, int]:
        """
        Link a task to previous tasks based on execution timing.

        Returns the updated ``(parent_n, root_n)`` indices.
        """
        tstart = output.wall_start
        tend = outputs[parent_n].wall_end
        # An output with only one timestamp cannot be linked reliably, but it is
        # still a valid task and must not prevent the remaining tasks from being
        # added.
        if tstart is None or tend is None:
            return parent_n, root_n
        if tstart >= tend:
            task.inputs.extend(
                [Link(name='Linked task', section=t) for t in tasks[parent_n:n]]
            )
            return n, parent_n
        if n != parent_n:
            task.inputs.extend(
                [Link(name='Linked task', section=t) for t in tasks[root_n:parent_n]]
            )
        return parent_n, root_n

    @log
    def map_convergence(self, archive: EntryArchive) -> None:
        """
        Normalize convergence targets and determine overall convergence status.
        """
        if not archive.data or not archive.data.outputs:
            return
        logger = self.map_convergence.__annotations__['logger']

        # Get convergence targets from method
        convergence_targets = self.method.get('convergence_targets')
        if not convergence_targets:
            return

        # Normalize each convergence target and collect results
        convergence_status = {}  # Map target -> is_reached
        relative_output = self._convergence_output(archive)
        for target in convergence_targets:
            kwargs = (
                {'relative_output': relative_output}
                if relative_output is not None
                else {}
            )
            is_reached = target.normalize(archive, logger, **kwargs)
            convergence_status[target] = is_reached

        # Create WorkflowConvergenceResults if needed.
        if not self.results.convergence:
            convergence_results = []
            for target in convergence_targets:
                result = WorkflowConvergenceResults()
                result.convergence_target_ref = target
                result.is_reached = convergence_status[target]
                convergence_results.append(result)
            if convergence_results:
                self.results.convergence = convergence_results

        # Determine overall convergence status
        all_reached = all(
            convergence_status[target]
            for target in convergence_targets
            if convergence_status[target] is not None
        )
        any_checked = any(
            convergence_status[target] is not None for target in convergence_targets
        )

        if any_checked:
            if self.results.get('is_converged') is None:
                self.results.is_converged = all_reached
            elif self.results.is_converged != all_reached:
                logger.warning(
                    f'Derived convergence ({all_reached}) differs from parsed convergence '
                    f'({self.results.is_converged}).'
                )

    def normalize(self, archive: EntryArchive, logger: BoundLogger):
        """
        Link tasks based on start and end times.
        """
        if not self.name:
            self.name: str = self.m_def.name

        self.map_inputs(archive, logger=logger)

        self.map_outputs(archive, logger=logger)

        self.map_tasks(archive, logger=logger)

        self.map_convergence(archive, logger=logger)

    def _resolve_convergence(
        self,
        archive_or_task: EntryArchive | SimulationTask,
        convergence_targets: list[WorkflowConvergenceTarget],
        logger: BoundLogger,
    ) -> list[WorkflowConvergenceResults]:
        """
        Helper method to resolve convergence targets for outputs.
        Used primarily for multi-step workflows like geometry optimization.

        Creates temporary copies of convergence targets, normalizes them, and returns
        WorkflowConvergenceResults with the convergence status.
        Note: Currently checks convergence against the last output
        in either the whole archive or the specific task depending on the context.
        """
        convergence_results = []

        for target in convergence_targets:
            # For multi-output scenarios, we may need to adjust the archive context
            # This is a simplified approach - child classes can override for more complex logic
            is_reached = target.normalize(archive_or_task, logger)

            # Create a result object that holds both the target and the convergence status
            result = WorkflowConvergenceResults()
            result.convergence_target_ref = target
            result.is_reached = is_reached
            convergence_results.append(result)

        return convergence_results


class SerialWorkflowResults(SimulationWorkflowResults):
    temperatures = SubSection(sub_section=Temperatures.m_def, repeats=True)

    pressures = SubSection(sub_section=Pressures.m_def, repeats=True)

    radii_of_gyration = SubSection(sub_section=RadiiOfGyration.m_def, repeats=True)

    free_energy_calculations = SubSection(
        sub_section=FreeEnergyCalculations.m_def, repeats=True
    )


class SerialWorkflow(SimulationWorkflow):
    """
    Base class for workflows where tasks are executed sequentially.
    """

    def _ordered_outputs(self, outputs) -> list:
        return ordered_configurations(outputs)

    def _link_generated_task(self, *args) -> tuple[int, int]:
        # Serial edges are established once below, independently of wall times.
        return args[-2], args[-1]

    @log
    def map_outputs(self, archive: EntryArchive, logger: BoundLogger) -> None:
        if not self.results:
            self.results = SerialWorkflowResults()
        logger = self.map_outputs.__annotations__['logger']
        super().map_outputs(archive, logger=logger)

    def normalize(self, archive: EntryArchive, logger: BoundLogger) -> None:
        super().normalize(archive, logger)

        if not self.tasks:
            logger.error(INCORRECT_N_TASKS)
            return

        def resolved(section):
            return section.m_resolved() if section is not None else None

        sibling_tasks = {
            id(resolved(task.task if isinstance(task, TaskReference) else task))
            for task in self.tasks
        }

        # Link every sibling to its immediate predecessor. Existing structure,
        # method or external-task inputs must not suppress the serial edge.
        for n, task in enumerate(self.tasks):
            if n == 0:
                inputs = self.inputs
                predecessor = None
            else:
                previous_task = self.tasks[n - 1]
                predecessor = resolved(
                    previous_task.task
                    if isinstance(previous_task, TaskReference)
                    else previous_task
                )
                inputs = [
                    Link(
                        name='Linked task',
                        section=predecessor,
                    )
                ]
            retained_inputs = []
            for link in task.inputs:
                target = resolved(link.section)
                if id(target) in sibling_tasks and target is not predecessor:
                    logger.warning(
                        'Removing a non-predecessor dependency from a serial workflow.',
                        task=task.name,
                    )
                else:
                    retained_inputs.append(link)
            task.inputs = retained_inputs
            linked = [resolved(link.section) for link in task.inputs]
            task.inputs.extend(
                link for link in inputs if resolved(link.section) not in linked
            )

        # add outputs of last task to outputs
        self.outputs.extend(
            [out for out in self.tasks[-1].outputs if out not in self.outputs]
        )


class ParallelWorkflow(SimulationWorkflow):
    """
    Base class for workflows where tasks are executed concurrently.
    """

    def _link_generated_task(self, *args) -> tuple[int, int]:
        # A parallel container does not acquire serial edges from wall clocks.
        return args[-2], args[-1]

    def normalize(self, archive: EntryArchive, logger: BoundLogger) -> None:
        super().normalize(archive, logger=logger)

        if not self.tasks:
            logger.error(INCORRECT_N_TASKS)
            return

        for task in self.tasks:
            if not task.inputs:
                # link inputs to all tasks
                task.inputs.extend(self.inputs)

                # link tasks outputs to outputs
                self.outputs.extend(
                    [out for out in task.outputs if out not in self.outputs]
                )


# TODO @all: Does this belong here?
class ElectronicStructureResults(SimulationWorkflowResults):
    """
    Contains definitions for results of an electronic structure simulation.
    """

    dos = Quantity(
        type=ElectronicDensityOfStates,
        description="""
        Reference to the electronic density of states output.
        """,
    )


m_package.__init_metainfo__()
