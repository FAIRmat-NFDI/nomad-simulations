#
# Copyright The NOMAD Authors.
#
# This file is part of NOMAD. See https://nomad-lab.eu for further info.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

import re
from hashlib import sha1
from typing import TYPE_CHECKING

import ase
import ase.units
import numpy as np
from ase.symbols import symbols2numbers
from matid import Classifier, SymmetryAnalyzer  # pylint: disable=import-error
from matid.classification.classifications import (
    Atom,
    Class0D,
    Class1D,
    Class2D,
    Class3D,
    Material2D,
    Surface,
)
from nomad.atomutils import Formula, get_normalized_wyckoff, search_aflow_prototype
from nomad.config import config
from nomad.datamodel.context import Context
from nomad.datamodel.data import ArchiveSection
from nomad.datamodel.metainfo.basesections.v2 import NestedSubSystem, System
from nomad.metainfo import (
    MEnum,
    MetainfoReferenceError,
    Quantity,
    Reference,
    SectionProxy,
    SubSection,
)
from nomad.metainfo.metainfo import Section
from nomad.units import ureg

from nomad_simulations.schema_packages.data_types import strictly_positive_int
from nomad_simulations.schema_packages.utils import log

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from nomad.datamodel.context import Context
    from nomad.datamodel.datamodel import EntryArchive
    from nomad.metainfo import Section
    from structlog.stdlib import BoundLogger

from nomad_simulations.schema_packages.particle_state import (
    AtomState,
    ElectronicState,
    ParticleState,
)

configuration = config.get_plugin_entry_point(
    'nomad_simulations.schema_packages:nomad_simulations_plugin'
)


def _check_implemented(func: 'Callable'):
    """
    Decorator to restrict the comparison functions to the same class.
    """

    def wrapper(self, other):
        if not isinstance(other, self.__class__):
            return NotImplemented
        return func(self, other)

    return wrapper


class PartialOrderElement:
    def __init__(self, representative_variable):
        self.representative_variable = representative_variable

    def __hash__(self):
        return self.representative_variable.__hash__()

    @_check_implemented
    def __eq__(self, other):
        return self.representative_variable == other.representative_variable

    @_check_implemented
    def __lt__(self, other):
        return False

    @_check_implemented
    def __gt__(self, other):
        return False

    def __le__(self, other):
        return self.__eq__(other)

    def __ge__(self, other):
        return self.__eq__(other)

    # __ne__ assumes that usage in a finite set with its comparison definitions


class HashedPositions(PartialOrderElement):
    # `representative_variable` is a `pint.Quantity` object

    def __hash__(self):
        hash_str = sha1(
            np.ascontiguousarray(
                np.round(
                    self.representative_variable.to_base_units().magnitude,
                    decimals=configuration.equal_cell_positions_tolerance,
                    out=None,
                )
            ).tobytes()
        ).hexdigest()
        return int(hash_str, 16)

    def __eq__(self, other):
        """Equality as defined between HashedPositions."""
        if (
            self.representative_variable is None
            or other.representative_variable is None
        ):
            return NotImplemented
        return np.allclose(self.representative_variable, other.representative_variable)


class Representation(ArchiveSection):
    """
    A comprehensive section containing all representation information of a system, including
    lattice vectors, periodic boundary conditions, positions, and symmetry-related data.

    This class unifies properties from:
    - GeometricSpace: geometric properties like vectors lengths, angles, volumes, coordinate systems
    - Cell: lattice vectors, periodic boundary conditions, supercell information
    - Structural data: atomic positions (Cartesian and fractional), Wyckoff positions, equivalent atoms

    This design allows for multiple representations of the same system (e.g., primitive,
    conventional, supercell) to coexist while maintaining a consistent interface.

    See the [Representation Architecture](https://nomad-lab.eu/prod/v1/staging/docs/howto/customization/plugins_dev.html)
    documentation for detailed information about the design philosophy and usage patterns.
    """

    name = Quantity(
        type=str,
        description="""
        Name of the specific representation. This can be used for easy identification.
        """,
    )

    coordinates_system = Quantity(
        type=MEnum('cartesian', 'cylindrical', 'spherical', 'ellipsoidal', 'polar'),
        default='cartesian',
        description="""
        Coordinate system convention used to interpret the positions quantity. Defaults to 'cartesian',
        which is used in practice for almost all simulation data.

        For 'cartesian', positions and lattice_vectors are expressed in an implicit Cartesian frame (x, y, z).

        | name       | description | dimensionalities | coordinates |
        |------------|-------------|------------------|-------------|
        | cartesian  | implicit Cartesian coordinate system | 1, 2, 3 | x, y, z |
        | cylindrical| cylindrical symmetry | 3 | r, theta, z |
        | spherical  | spherical symmetry | 3 | r, theta, phi |
        | ellipsoidal| spherically elongated system | 3 | r, theta, phi |
        | polar      | spherical symmetry | 2 | r, theta |
        """,
    )  # ? in practice we use cartesian only...

    # TODO: in the future, we may need to disambiguate between "basis vectors of the reference frame" and "lattice vectors"
    # in cases where the terminology could be confusing. The lattice vectors define the periodic cell,
    # while the reference frame basis vectors (x, y, z) are implicit and not stored.
    lattice_vectors = Quantity(
        type=np.float64,
        shape=[3, 3],
        unit='meter',
        description="""
        Lattice vectors of the simulated cell, stored as a 3x3 matrix where each row is a lattice vector.
        The first index runs over each lattice vector (a, b, c). The second index runs over the
        implicit Cartesian coordinate system (x, y, z), the same frame used for positions.
        """,
    )

    periodic_boundary_conditions = Quantity(
        type=bool,
        shape=[3],
        description="""
        Denotes whether periodic boundary conditions are applied. Runs over each axis.
        Requires `lattice_vectors` to be defined, else it is left empty.
        """,
    )

    volume = Quantity(
        type=np.float64,
        unit='meter ** 3',
        description="""
        Volume of a 3D real space entity.
        """,
    )

    area = Quantity(
        type=np.float64,
        unit='meter ** 2',
        description="""
        Area of a 2D real space entity.
        """,
    )

    length = Quantity(
        type=np.float64,
        unit='meter',
        description="""
        Total length of a 1D real space entity.
        """,
    )

    boundary_area = Quantity(
        type=np.float64,
        unit='meter ** 2',
        description="""
        Surface area of a 3D real space entity.
        """,
    )

    boundary_length = Quantity(
        type=np.float64,
        unit='meter',
        description="""
        Length of the boundary of a 2D real space entity.
        """,
    )

    fractional_coordinates = (
        Quantity(  # TODO rename to fractional_positions for consistency
            type=np.float64,
            shape=['*', 3],
            description="""
            Fractional coordinates of all atoms in the system with respect to the lattice vectors.
            Values typically range from 0 to 1 within the unit cell, though atoms may lie outside
            this range in non-periodic directions or due to wrapping conventions.
        """,
        )
    )

    local_symmetry = SubSection(sub_section='LocalSymmetry')


class AlternativeRepresentation(Representation):
    """
    A representation relative to another, reference representation, typically the original computed system.
    """

    # Mimics spglib's dataset['origin_shift'] from get_symmetry_dataset()
    origin_shift = Quantity(
        type=np.float64,
        shape=[3],
        description="""
        Translation vector relating the origin of this representation to the reference representation,
        expressed in fractional coordinates. Together with transformation_matrix, defines how fractional
        coordinates transform between representations: x_alt = P @ x_ref + p, where both representations
        use the same implicit Cartesian frame but different lattice vectors. Commonly used to relate
        input cells to standardized conventional cells in symmetry analysis (e.g., from [spglib](https://spglib.readthedocs.io/en/latest/definition.html)).
        """,
    )

    # Mimics spglib's dataset['transformation_matrix'] from get_symmetry_dataset()
    transformation_matrix = Quantity(
        type=np.float64,
        shape=[3, 3],
        description="""
        Transformation matrix P relating lattice vectors between this representation and the reference
        representation. Lattice vectors transform as: (a_alt, b_alt, c_alt) = (a_ref, b_ref, c_ref) @ P^-1.
        Together with origin_shift, defines how fractional coordinates transform: x_alt = P @ x_ref + p.
        Both representations use the same implicit Cartesian frame; this matrix only changes how fractional
        coordinates are expressed relative to different lattice vectors. Commonly used in symmetry analysis
        to relate input cells to standardized conventional cells (e.g., from [spglib](https://spglib.readthedocs.io/en/latest/definition.html)).
        """,
    )

    crystal_cell_type = Quantity(
        type=MEnum('primitive', 'conventional'),
        description="""
        Representation type of the cell structure. It might be:
            - 'primitive' as the primitive unit cell,
            - 'conventional' as the conventional cell used for referencing.
        """,
    )

    supercell_matrix = Quantity(
        type=np.int32,
        shape=[3, 3],
        description="""
        Specifies the matrix that transforms the primitive unit cell into the supercell in
        which the actual calculation is performed. In the easiest example, it is a diagonal
        matrix whose elements multiply the lattice_vectors, e.g., [[3, 0, 0], [0, 3, 0], [0, 0, 3]]
        is a $3 x 3 x 3$ superlattice.
        """,
    )


class LocalSymmetry(ArchiveSection):
    """
    Base class for per-particle local symmetry information.

    Provides polymorphic interface for different types of local symmetry data.
    Each representation can have its own LocalSymmetry since particle counts differ.
    Some quantities in this section, such as `equivalent_atoms`, are intentionally
    atom-specific because they originate from crystallographic analysis of atomic
    structures.
    """

    equivalent_atoms = Quantity(
        type=np.int32,
        shape=['*'],
        description="""
        Equivalence grouping of atomic sites by symmetry operations.
        Atomic sites with the same index value are symmetrically equivalent.

        This quantity is intentionally atom-specific. It reflects crystallographic
        symmetry analysis on atomic structures and should not be interpreted as a
        generic particle-equivalence relation for arbitrary `ParticleState` subclasses.

        Examples:
            - [0, 1, 2, 3]: all four atomic sites are non-equivalent
            - [0, 0, 0, 3]: first three atomic sites are equivalent, fourth is unique
        """,
    )

    @staticmethod
    def _get_particle_count_from_parent(parent: 'Representation') -> int | None:
        """
        Determine particle count from parent representation.

        Checks multiple sources in order of preference:
        1. fractional_coordinates length (preferred for crystal structures)
        2. positions length (fallback for Cartesian-only systems)
        3. explicit n_particles attribute (fallback for abstract representations)

        Args:
            parent: The parent Representation instance.

        Returns:
            int | None: The number of particles, or None if it cannot be determined.
        """
        if (
            hasattr(parent, 'fractional_coordinates')
            and parent.fractional_coordinates is not None
        ):
            return len(parent.fractional_coordinates)
        if hasattr(parent, 'positions') and parent.positions is not None:
            return len(parent.positions)
        if hasattr(parent, 'n_particles') and parent.n_particles is not None:
            return parent.n_particles
        return None

    def _validate_array_lengths(self, n_particles: int, logger: 'BoundLogger') -> None:
        """
        Validate that all variable-length arrays match the expected particle count.

        Checks each quantity with shape ['*'] and logs a warning if the array length
        doesn't match n_particles.

        Args:
            n_particles: Expected number of particles.
            logger: The logger to log messages.
        """
        for field_name, quantity in self.m_def.all_quantities.items():
            if quantity.shape and quantity.shape[0] == '*':
                field_value = getattr(self, field_name, None)
                if field_value is not None and len(field_value) != n_particles:
                    logger.warning(
                        f'{self.__class__.__name__}.{field_name} length ({len(field_value)}) '
                        f'does not match n_particles ({n_particles})'
                    )

    def normalize(self, archive: 'EntryArchive', logger: 'BoundLogger') -> None:
        """Validate array dimensions match parent representation particle count."""
        super().normalize(archive, logger)

        parent = self.m_parent
        if not isinstance(parent, Representation | Configuration):
            logger.warning(
                'LocalSymmetry parent is not a Configuration or Representation → validation skipped.'
            )
            return

        n_particles = self._get_particle_count_from_parent(parent)
        if n_particles is None:
            logger.warning(
                'LocalSymmetry could not determine n_particles from parent → validation skipped.'
            )
            return

        self._validate_array_lengths(n_particles, logger)


class LocalCrystalSymmetry(LocalSymmetry):
    """
    Crystallographic local symmetry for particles in a crystal structure.

    Stores Wyckoff positions, site symmetries, and multiplicities for each particle
    in the representation.
    """

    site_symmetries = Quantity(
        type=str,
        shape=['*'],
        description="""
        Crystallographic point group symbol for each particle site in Hermann-Mauguin notation.

        Each symbol (e.g., '3m', 'mmm', '432', '1') describes the local symmetry operations
        that leave the atomic site invariant within the crystal structure. These are the
        site symmetry groups—subgroups of the full space group that preserve the specific
        atomic position.

        The site symmetry is intrinsically linked to the Wyckoff position: atoms at the same
        Wyckoff position share the same site symmetry, though the converse is not always true.
        Higher symmetry positions (lower Wyckoff letters like 'a') typically have higher-order
        site symmetries.

        **Source**: Determined via spglib symmetry analysis (accessed through MatID), which
        uses the geometric positions of atoms to identify symmetry operations.

        Examples:
        - '1' - No symmetry (general position)
        - '3m' - Threefold rotation with mirror plane
        - 'mmm' - Three perpendicular mirror planes (orthorhombic)
        - '-43m' - Cubic tetrahedral symmetry
        """,
    )

    wyckoff_letters = Quantity(
        type=str,
        shape=['*'],
        description="""
        Wyckoff letter designation for each atomic position in this representation.

        Wyckoff positions are the crystallographically distinct positions in a space group, as defined in the
        **International Tables for Crystallography** and accessible through resources like the **Bilbao
        Crystallographic Server** (https://www.cryst.ehu.es/) and the **International Union of Crystallography
        databases** (https://www.iucr.org/resources/data).

        The Wyckoff letter (a, b, c, ...) identifies positions in order of **decreasing site symmetry**, with
        `a` typically representing the **highest symmetry** (most special) position.

        **Important**:
        Wyckoff positions are determined using **geometric space group analysis** (via spglib/MatID),
        which considers **only atomic positions** and ignores chemical species.
        This means atoms of different elements may share the same Wyckoff designation
        if they occupy geometrically equivalent positions.
        For complete crystallographic uniqueness, combine `wyckoff_letters` with chemical information.

        Use the `wyckoff_sites` property to get the combined multiplicity+letter format (e.g., "1a", "2b").

        References:
        - International Tables for Crystallography, Volume A: Space-group symmetry
          (https://it.iucr.org/)
        - Aroyo, M.I. et al. (2006). "Bilbao Crystallographic Server." Z. Kristallogr. 221, 15-27
        - Aroyo, M.I. et al. (2011). "Crystallography online: Bilbao Crystallographic Server."
          Bulg. Chem. Commun. 43, 183-197
        """,
    )

    site_multiplicities = Quantity(
        type=np.int32,
        shape=['*'],
        description="""
        Multiplicity of the Wyckoff site for each particle.

        The **multiplicity** indicates how many symmetrically equivalent positions are generated by
        applying all space group operations to this Wyckoff site within the **conventional unit cell**.

        For example:
        - Multiplicity 1: Special position with highest symmetry (unique in the unit cell)
        - Multiplicity 2, 4, 8, etc.: Positions with lower symmetry that appear multiple times

        Note: The multiplicity is determined from the conventional cell. In primitive cells or supercells,
        fewer or more atoms of this type may be present, but the multiplicity value remains the same
        as it's an intrinsic property of the Wyckoff position.
        """,
    )

    @property
    def wyckoff_sites(self) -> list[str] | None:
        """
        Wyckoff site designation formatted as `<multiplicity><letter>` (e.g., `1a`, `2b`),
        following International Tables for Crystallography notation
        (https://it.iucr.org/).

        This property combines `wyckoff_letters` and `site_multiplicities` into a convenient
        single format matching the notation commonly used in crystallography literature.

        Returns:
            list[str] | None: List of Wyckoff site annotations in format "multiplicity+letter",
            or None if either wyckoff_letters or site_multiplicities is not set.

        Examples:
            - ['1a', '2b', '2b', '4c', '4c', '4c', '4c'] indicates:
              • 1 atom at Wyckoff position 'a' (special position, multiplicity 1)
              • 2 symmetrically equivalent atoms at Wyckoff position 'b' (multiplicity 2)
              • 4 symmetrically equivalent atoms at Wyckoff position 'c' (multiplicity 4)
        """
        if self.wyckoff_letters is None or self.site_multiplicities is None:
            return None
        if len(self.wyckoff_letters) != len(self.site_multiplicities):
            return None
        return [
            f'{mult}{letter}'
            for letter, mult in zip(self.wyckoff_letters, self.site_multiplicities)
        ]


class GlobalSymmetry(ArchiveSection):
    """
    A base section specifying the global symmetry of the corresponding `SystemDefinition` or `Configuration` at large,
    which can be used for categorization and lookup. It does not define local, site-specific symmetry.
    """


class GlobalCrystalSymmetry(GlobalSymmetry):
    """
    A symmetry section specialized for identifying bulk crystal space groups.

    This section stores crystallographic symmetry information extracted from the atomic structure,
    including space group identifiers, Bravais lattice type, and structural prototype classifications.

    Note: this information can be extracted via normalization using the MatID package, if a representative `Configuration`
    is specified.
    """

    lattice_type = Quantity(
        type=MEnum(
            'a - triclinic',
            'm - monoclinic',
            'o - orthorhombic',
            't - tetragonal',
            'r - trigonal',
            'h - hexagonal',
            'c - cubic',
            'mp - oblique',
            'op - rectangular',
            'oc - centered rectangular',
            'tp - square',
            'hp - hexagonal 2D',
            'ap - linear',
        ),
        description="""
        Bravais lattice type (crystal family classification).

        The first lowercase letter of Pearson notation, identifying the crystal family
        based on lattice symmetry:

        **3D lattices:**
        - a: triclinic
        - m: monoclinic
        - o: orthorhombic
        - t: tetragonal
        - r: trigonal
        - h: hexagonal
        - c: cubic

        **2D lattices:**
        - mp: oblique
        - op: rectangular
        - oc: centered rectangular
        - tp: square
        - hp: hexagonal 2D

        **1D lattices:**
        - ap: linear

        This quantity enables independent querying of crystal families
        (e.g., "all cubic systems" regardless of centering type).
        """,
    )

    lattice_centering = Quantity(
        type=MEnum(
            'P - primitive',
            'R - rhombohedral',
            'S - face centred',
            'I - body centred',
            'F - all faces centred',
            'c - centered 2D',
            'p - primitive 2D/1D',
        ),
        description="""
        Lattice centering type.

        The second uppercase letter of Pearson notation, describing how lattice points
        are distributed within the conventional unit cell:

        **3D centerings:**
        - P: primitive (lattice points only at cell corners)
        - R: rhombohedral (hexagonal setting with 2/3, 1/3 centering)
        - S: face centered (one pair of opposite faces centered)
        - I: body centered (center of cell)
        - F: all faces centered (all faces have centered points)

        **2D centerings:**
        - c: centered rectangular
        - p: primitive 2D

        **1D centerings:**
        - p: primitive 1D

        This quantity enables independent querying of centering types
        (e.g., "all face-centered lattices" regardless of crystal family).
        """,
    )

    hall_symbol = Quantity(
        type=str,
        description="""
        Hall symbol for this system describing the minimum number of symmetry operations
        needed to uniquely define a space group. See https://cci.lbl.gov/sginfo/hall_symbols.html.
        Examples:
            - `F -4 2 3`,
            - `-P 4 2`,
            - `-F 4 2 3`.
        """,
    )

    hall_number = Quantity(
        type=np.int32,
        description="""
        Hall number uniquely identifying the Hall symbol. This is an integer from 1 to 530
        for 3D space groups, providing a numerical index into the Hall symbol table.
        Different settings or origin choices of the same space group have different Hall numbers.
        """,
    )

    point_group_symbol = Quantity(
        type=str,
        description="""
        Symbol of the crystallographic point group in the Hermann-Mauguin notation. See
        https://en.wikipedia.org/wiki/Crystallographic_point_group. Examples:
            - `-43m`,
            - `4/mmm`,
            - `m-3m`.
        """,
    )

    space_group_number = Quantity(
        type=np.int32,
        description="""
        Specifies the International Union of Crystallography (IUC) space group number of the 3D
        space group of this system. See https://en.wikipedia.org/wiki/List_of_space_groups.
        Examples:
            - `216`,
            - `123`,
            - `225`.
        """,
    )

    space_group_symbol = Quantity(
        type=str,
        description="""
        Specifies the International Union of Crystallography (IUC) space group symbol of the 3D
        space group of this system. See https://en.wikipedia.org/wiki/List_of_space_groups.
        Examples:
            - `F-43m`,
            - `P4/mmm`,
            - `Fm-3m`.
        """,
    )

    strukturbericht_designation = Quantity(
        type=str,
        description="""
        Classification of the material according to the historically grown and similar crystal
        structures ('strukturbericht'). Useful when using altogether with `space_group_symbol`.
        Examples:
            - `C1B`, `B3`, `C15b`,
            - `L10`, `L60`,
            - `L21`.

        Extracted from the AFLOW encyclopedia of crystallographic prototypes.
        """,
    )

    prototype_formula = Quantity(
        type=str,
        description="""
        The formula of the prototypical material for this structure as extracted from the
        AFLOW encyclopedia of crystallographic prototypes. It is a string with the chemical
        symbols:
            - https://aflowlib.org/prototype-encyclopedia/chemical_symbols.html
        """,
    )

    prototype_aflow_id = Quantity(
        type=str,
        description="""
        The identifier of this structure in the AFLOW encyclopedia of crystallographic prototypes:
            http://www.aflowlib.org/prototype-encyclopedia/index.html
        """,
    )

    analysis_origin_shift = Quantity(
        type=np.float64,
        shape=[3],
        description="""
        Origin shift vector (3-element) applied by spglib during symmetry standardization.

        This vector describes the shift from the standardized origin to the input structure's
        origin in fractional coordinates. During symmetry analysis, spglib may shift the origin
        to align with conventional crystallographic settings (e.g., placing inversion centers
        or high-symmetry points at the origin).

        The shift is applied as: **r_input = r_standardized + origin_shift**

        where r_input is a position in the input structure and r_standardized is the
        corresponding position in the standardized cell.

        **Source**: Extracted from spglib's symmetry dataset via MatID's `SymmetryAnalyzer`.

        **Note**: This transformation is specific to the symmetry analysis process and is
        distinct from user-defined representation transformations.

        See: https://spglib.readthedocs.io/en/stable/definition.html
        """,
    )

    analysis_transformation_matrix = Quantity(
        type=np.float64,
        shape=[3, 3],
        description="""
        Transformation matrix (3×3) from input lattice vectors to standardized lattice vectors.

        This matrix describes how spglib transforms the input unit cell into a standardized
        conventional cell during symmetry analysis. The transformation is defined such that:

        **L_input = L_standardized @ transformation_matrix**

        where L_input is the matrix of input lattice vectors (as columns) and L_standardized
        is the matrix of standardized lattice vectors.

        The standardization process orients the cell according to conventional crystallographic
        settings for the identified space group, which may involve:
        - Reorienting axes to align with symmetry elements
        - Converting between primitive and conventional cells
        - Standardizing the choice of basis vectors

        **Source**: Extracted from spglib's symmetry dataset via MatID's `SymmetryAnalyzer`.

        **Note**: This is specifically the transformation applied during symmetry detection
        and is distinct from user-defined representation transformations.

        See: https://spglib.readthedocs.io/en/stable/definition.html
        """,
    )

    def _parse_bravais_lattice_pearson(
        self, pearson: str, logger: 'BoundLogger'
    ) -> tuple[str | None, str | None]:
        """
        Parse a Pearson notation string into lattice_type and lattice_centering components.

        Pearson notation is a two-letter code where:
        - First letter indicates crystal family (a, m, o, t, r, h, c for 3D; mp, op, oc, tp, hp, ap for 2D/1D)
        - Second letter indicates centering (P, I, F, S, R for 3D; p, c for 2D)

        Args:
            pearson (str): Pearson notation string (e.g., "cF" for cubic face-centered).
            logger (BoundLogger): The logger to log messages.

        Returns:
            tuple[str | None, str | None]: A tuple of (lattice_type, lattice_centering) MEnum values,
            or (None, None) if parsing fails.
        """
        if not pearson or len(pearson) < 2:
            logger.warning(f'Invalid Pearson notation: {pearson}')
            return None, None

        # Mapping from Pearson first character to lattice_type MEnum
        family_map = {
            'a': 'a - triclinic',
            'm': 'm - monoclinic',
            'o': 'o - orthorhombic',
            't': 't - tetragonal',
            'r': 'r - trigonal',
            'h': 'h - hexagonal',
            'c': 'c - cubic',
            'mp': 'mp - oblique',
            'op': 'op - rectangular',
            'oc': 'oc - centered rectangular',
            'tp': 'tp - square',
            'hp': 'hp - hexagonal 2D',
            'ap': 'ap - linear',
        }

        # Mapping from Pearson second character to lattice_centering MEnum
        centering_map = {
            'P': 'P - primitive',
            'I': 'I - body centred',
            'F': 'F - all faces centred',
            'S': 'S - face centred',
            'R': 'R - rhombohedral',
            'c': 'c - centered 2D',
            'p': 'p - primitive 2D/1D',
        }

        # Extract family and centering from Pearson notation
        # Try two-character family codes first (2D/1D), then single-character (3D)
        pearson_lower = pearson.lower()
        if len(pearson_lower) >= 3 and pearson_lower[:2] in family_map:
            family_code = pearson_lower[:2]
            centering_code = pearson[2] if len(pearson) > 2 else ''
        else:
            family_code = pearson_lower[0]
            centering_code = pearson[1] if len(pearson) > 1 else ''

        lattice_type = family_map.get(family_code)
        lattice_centering = centering_map.get(centering_code)

        if not lattice_type:
            logger.warning(f'Unknown crystal family in Pearson notation: {family_code}')
        if not lattice_centering:
            logger.warning(f'Unknown centering in Pearson notation: {centering_code}')

        return lattice_type, lattice_centering

    @property
    def bravais_lattice(self) -> str | None:
        """
        Reconstructs the Pearson notation from lattice_type and lattice_centering.

        This property provides backward compatibility for code that expects the combined
        Pearson notation string. Handles both single-character (3D) and multi-character
        (2D/1D) family codes:
        - 3D examples: "cF" (cubic face-centered), "tI" (tetragonal body-centered)
        - 2D/1D examples: "mpp" (oblique primitive), "ocp" (centered rectangular primitive)

        Returns:
            str | None: Pearson notation string, or None if components are not set.
        """
        if not self.lattice_type or not self.lattice_centering:
            return None

        # Extract the letter codes from the MEnum values
        # MEnum format is "X - description", we need just the first character(s)
        family_code = self.lattice_type.split(' - ')[0] if self.lattice_type else ''
        centering_code = (
            self.lattice_centering.split(' - ')[0] if self.lattice_centering else ''
        )

        return (
            f'{family_code}{centering_code}' if family_code and centering_code else None
        )

    @staticmethod
    def _conventional_multiplicity_map(
        symmetry_analyzer: 'SymmetryAnalyzer',
    ) -> 'dict[str, int]':
        """
        `{wyckoff_letter: multiplicity}` read from MatID's conventional Wyckoff sets, where the
        multiplicity is the conventional-cell orbit size per the International Tables for
        Crystallography (https://it.iucr.org/). A thin adapter over `symmetry_analyzer`, which
        already guarantees a representable conventional cell. `return_parameters=False` skips the
        slow free-parameter fitting, as only the letters and multiplicities are needed here.

        Cheap to call at each site rather than threading the result around: MatID memoizes the
        expensive intermediates (spglib dataset, conventional system, Wyckoff letters, equivalent
        atoms) on the `symmetry_analyzer` instance, so only the light Wyckoff-set assembly repeats.
        """
        return {
            str(wyckoff_set.wyckoff_letter): int(wyckoff_set.multiplicity)
            for wyckoff_set in symmetry_analyzer.get_wyckoff_sets_conventional(
                return_parameters=False
            )
        }

    @staticmethod
    def _intrinsic_site_multiplicities(
        multiplicity_map: 'dict[str, int]',
        wyckoff_letters: 'np.ndarray | list',
    ) -> list[int]:
        """
        Intrinsic (conventional-cell) Wyckoff multiplicity per atom, mapping `wyckoff_letters`
        through `multiplicity_map`. Cell-invariant: it depends only on the (MatID-invariant)
        Wyckoff letter, not on the input cell's atom count.
        """
        return [multiplicity_map[str(letter)] for letter in wyckoff_letters]

    def resolve_analyzed_cell(
        self,
        symmetry_analyzer: 'SymmetryAnalyzer',
        cell_type: str,
        logger: 'BoundLogger',
    ) -> 'AlternativeRepresentation | None':
        """
        Resolves the `AlternativeRepresentation` section from the `SymmetryAnalyzer` object and the cell_type
        (primitive or conventional).

        Args:
            symmetry_analyzer (SymmetryAnalyzer): The `SymmetryAnalyzer` object used to resolve.
            cell_type (str): The type of cell to resolve, either 'primitive' or 'conventional'.
            logger (BoundLogger): The logger to log messages.

        Returns:
            The resolved `AlternativeRepresentation` section, or None (logged as an
            error) if `cell_type` is not supported or MatID cannot build the cell.
        """
        # Self-computed here rather than threaded in: MatID's per-instance memoization makes
        # recomputation across cells cheap (see `_conventional_multiplicity_map`).
        multiplicity_map = self._conventional_multiplicity_map(symmetry_analyzer)
        # Define a mapping for each supported cell type
        cell_type_map = {
            'primitive': {
                'wyckoff': symmetry_analyzer.get_wyckoff_letters_primitive,
                'equivalent': symmetry_analyzer.get_equivalent_atoms_primitive,
                'system': symmetry_analyzer.get_primitive_system,
            },
            'conventional': {
                'wyckoff': symmetry_analyzer.get_wyckoff_letters_conventional,
                'equivalent': symmetry_analyzer.get_equivalent_atoms_conventional,
                'system': symmetry_analyzer.get_conventional_system,
            },
        }

        mapping = cell_type_map.get(cell_type)
        if mapping is None:
            logger.error('Cell type %s is not supported.', cell_type)
            return None

        try:
            # We only need the system to extract cell information
            system = mapping['system']()
        except Exception as e:
            logger.error('Error extracting symmetry data', exc_info=e)
            return None

        cell = system.get_cell()

        # Create the representation with geometry
        cell_section = AlternativeRepresentation()
        if cell_type is not None:
            cell_section.name = cell_type
        cell_section.lattice_vectors = cell * ureg.angstrom

        try:
            cell_section.volume = cell.volume * ureg.angstrom**3
        except Exception as exc:
            logger.warning(
                'Failed to extract geometric-space data from ASE cell.',
                exc_info=exc,
            )

        # Populate local symmetry information
        try:
            wyckoff = mapping['wyckoff']()
            equivalent = mapping['equivalent']()
            if wyckoff is not None or equivalent is not None:
                cell_section.local_symmetry = LocalCrystalSymmetry()
                if wyckoff is not None:
                    cell_section.local_symmetry.wyckoff_letters = wyckoff

                    # Site multiplicities are the intrinsic (conventional-cell) Wyckoff
                    # multiplicities, so they are invariant under the choice of input cell.
                    cell_section.local_symmetry.site_multiplicities = (
                        self._intrinsic_site_multiplicities(multiplicity_map, wyckoff)
                    )

                if equivalent is not None:
                    cell_section.local_symmetry.equivalent_atoms = equivalent
        except Exception as exc:
            logger.warning(
                f'Failed to extract local symmetry for {cell_type} cell.',
                exc_info=exc,
            )

        return cell_section

    def resolve_bulk_symmetry(
        self, configuration_section: 'Configuration', logger: 'BoundLogger'
    ) -> 'tuple[AlternativeRepresentation | None, AlternativeRepresentation | None]':
        """
        Resolves the symmetry of the material being simulated using MatID and the
        originally parsed data of a `Configuration`. It generates two other
        `AlternativeRepresentation` sections (the primitive and standardized cells), as well as populating
        the `Symmetry` section and updating the configuration with Wyckoff and equivalent atoms data.

        Args:
            configuration_section (Configuration): The `Configuration` section that the symmetry
            uses in MatID.SymmetryAnalyzer().
            logger (BoundLogger): The logger to log messages.
        Returns:
            The primitive and standardized `AlternativeRepresentation` sections, if resolved.
        """
        symmetry = {}
        try:
            ase_atoms = configuration_section.to_ase_atoms(logger=logger)
            symmetry_analyzer = SymmetryAnalyzer(
                ase_atoms, symmetry_tol=configuration.symmetry_tolerance
            )
        except ValueError as e:
            logger.debug(
                'Symmetry analysis with MatID is not available.', details=str(e)
            )
            return None, None
        except Exception as e:
            logger.warning('Symmetry analysis with MatID failed.', exc_info=e)
            return None, None

        # We store symmetry_analyzer info in a dictionary
        bravais_pearson = symmetry_analyzer.get_bravais_lattice()
        if bravais_pearson:
            lattice_type, lattice_centering = self._parse_bravais_lattice_pearson(
                bravais_pearson, logger
            )
            symmetry['lattice_type'] = lattice_type
            symmetry['lattice_centering'] = lattice_centering

        symmetry['hall_symbol'] = symmetry_analyzer.get_hall_symbol()
        symmetry['hall_number'] = symmetry_analyzer.get_hall_number()
        symmetry['point_group_symbol'] = symmetry_analyzer.get_point_group()
        symmetry['space_group_number'] = symmetry_analyzer.get_space_group_number()
        symmetry['space_group_symbol'] = (
            symmetry_analyzer.get_space_group_international_short()
        )

        # Populate analysis_origin_shift, analysis_transformation_matrix, and
        # site_symmetries from the spglib dataset
        dataset = None
        try:
            dataset = symmetry_analyzer.get_symmetry_dataset()
            if dataset is not None:
                # Use attribute access (modern spglib API) with fallback to dict access
                symmetry['analysis_origin_shift'] = (
                    dataset.origin_shift
                    if hasattr(dataset, 'origin_shift')
                    else dataset.get('origin_shift')
                )
                symmetry['analysis_transformation_matrix'] = (
                    dataset.transformation_matrix
                    if hasattr(dataset, 'transformation_matrix')
                    else dataset.get('transformation_matrix')
                )
        except Exception as e:
            logger.warning(
                f'Could not extract analysis transformation data from symmetry dataset: {e}'
            )

        # Populating the Configuration local_symmetry information
        # Conventional-cell Wyckoff multiplicity map for the original cell's site multiplicities;
        # the primitive/conventional representations below self-compute their own.
        multiplicity_map = self._conventional_multiplicity_map(symmetry_analyzer)

        original_wyckoff = symmetry_analyzer.get_wyckoff_letters_original()
        original_equivalent_atoms = symmetry_analyzer.get_equivalent_atoms_original()

        if not configuration_section.local_symmetry:
            configuration_section.local_symmetry = LocalCrystalSymmetry()

        configuration_section.local_symmetry.wyckoff_letters = original_wyckoff
        configuration_section.local_symmetry.equivalent_atoms = (
            original_equivalent_atoms
        )

        # Site multiplicities are the intrinsic (conventional-cell) Wyckoff multiplicities,
        # mapped from the wyckoff letters, so they are invariant under the choice of input cell.
        configuration_section.local_symmetry.site_multiplicities = (
            self._intrinsic_site_multiplicities(multiplicity_map, original_wyckoff)
        )

        # Populate site_symmetries (point group symbols) from symmetry dataset
        try:
            if dataset is not None:
                site_syms = (
                    dataset.site_symmetry_symbols
                    if hasattr(dataset, 'site_symmetry_symbols')
                    else dataset.get('site_symmetry_symbols')
                )
                if site_syms is not None:
                    # Convert to list and strip leading dots from symbols (e.g., '.3m' -> '3m')
                    # The dots are used by spglib but not standard in Hermann-Mauguin notation
                    configuration_section.local_symmetry.site_symmetries = [
                        sym.lstrip('.') if isinstance(sym, str) else sym
                        for sym in site_syms
                    ]
        except Exception as e:
            logger.warning(
                f'Could not extract site symmetry symbols from symmetry dataset: {e}'
            )

        # Populating the primitive Cell information
        primitive_cell = self.resolve_analyzed_cell(
            symmetry_analyzer=symmetry_analyzer,
            cell_type='primitive',
            logger=logger,
        )

        # Populating the conventional Cell information
        conventional_cell = self.resolve_analyzed_cell(
            symmetry_analyzer=symmetry_analyzer,
            cell_type='conventional',
            logger=logger,
        )

        # Getting prototype_formula, prototype_aflow_id, and strukturbericht designation from
        # standarized Wyckoff numbers and the space group number
        if symmetry.get('space_group_number') and conventional_cell is not None:
            # Retrieve the expanded conventional system (an ASE.Atoms object) from the analyzer.
            conventional_system = symmetry_analyzer.get_conventional_system()
            # Use the conventional system to get the expanded atomic numbers.
            conventional_num = conventional_system.get_atomic_numbers()
            # Get conventional wyckoff letters from the analyzer
            conventional_wyckoff = symmetry_analyzer.get_wyckoff_letters_conventional()
            norm_wyckoff = get_normalized_wyckoff(
                atomic_numbers=conventional_num, wyckoff_letters=conventional_wyckoff
            )
            aflow_prototype = search_aflow_prototype(
                space_group=symmetry.get('space_group_number'),
                norm_wyckoff=norm_wyckoff,
            )
            if aflow_prototype:
                strukturbericht = aflow_prototype.get('Strukturbericht Designation')
                strukturbericht = (
                    re.sub('[$_{}]', '', strukturbericht)
                    if strukturbericht != 'None'
                    else None
                )
                prototype_aflow_id = aflow_prototype.get('aflow_prototype_id')
                prototype_formula = aflow_prototype.get('Prototype')
                symmetry['strukturbericht_designation'] = strukturbericht
                symmetry['prototype_aflow_id'] = prototype_aflow_id
                symmetry['prototype_formula'] = prototype_formula

        # Populating Symmetry section
        for key, val in self.m_def.all_quantities.items():
            self.m_set(val, symmetry.get(key))

        return primitive_cell, conventional_cell


# Backward compatibility alias
Symmetry = GlobalCrystalSymmetry


class ChemicalFormula(ArchiveSection):
    """
    A base section used to store the chemical formulas of a `SystemDefinition` in different formats.
    """

    descriptive = Quantity(
        type=str,
        description="""
        The chemical formula of the system as a string to be descriptive of the computation.
        It is derived from `elemental_composition` if not specified, with non-reduced integer
        numbers for the proportions of the elements.
        """,
    )

    reduced = Quantity(
        type=str,
        description="""
        Alphabetically sorted chemical formula with reduced integer chemical proportion
        numbers. The proportion number is omitted if it is 1.
        """,
    )

    iupac = Quantity(
        type=str,
        description="""
        Chemical formula where the elements are ordered using a formal list based on
        electronegativity as defined in the IUPAC nomenclature of inorganic chemistry (2005):

            - https://en.wikipedia.org/wiki/List_of_inorganic_compounds

        Contains reduced integer chemical proportion numbers where the proportion number
        is omitted if it is 1.
        """,
    )

    hill = Quantity(
        type=str,
        description="""
        Chemical formula where Carbon is placed first, then Hydrogen, and then all the other
        elements in alphabetical order. If Carbon is not present, the order is alphabetical.
        """,
    )

    anonymous = Quantity(
        type=str,
        description="""
        Formula with the elements ordered by their reduced integer chemical proportion
        number, and the chemical species replaced by alphabetically ordered letters. The
        proportion number is omitted if it is 1.

        Examples: H2O becomes A2B and H2O2 becomes AB. The letters are drawn from the English
        alphabet that may be extended by increasing the number of letters: A, B, ..., Z, Aa, Ab
        and so on. This definition is in line with the similarly named OPTIMADE definition.
        """,
    )

    def resolve_chemical_formulas(self, formula: Formula) -> None:
        """
        Resolves the chemical formulas of the `SystemDefinition` in different formats.

        Args:
            formula (Formula): The Formula object from NOMAD atomutils containing the chemical formulas.
        """
        self.descriptive = formula.format(fmt='descriptive')
        self.reduced = formula.format(fmt='reduced')
        self.iupac = formula.format(fmt='iupac')
        self.hill = formula.format(fmt='hill')
        self.anonymous = formula.format(fmt='anonymous')


# Add backward compatibility property for surface_area -> boundary_area using lambdas
setattr(
    Representation,
    'surface_area',
    property(
        lambda self: self.boundary_area,
        lambda self, value: setattr(self, 'boundary_area', value),
    ),
)


class SystemDefinition(System):  # SlowVaryingModel
    """
    Identity of the simulated particles: their states, their grouping into subsystems,
    bonds, formulas, charge and spin, together with the periodic boundary conditions.

    A system definition varies slowly compared to the configurations that reference it,
    at worst as often. Several configurations normally reference the same system
    definition; a run whose composition changes has several.

    Definitions:
        - `name` refers to all the verbose and user-dependent naming of the system,
        - `type` refers to the type of the system (atom, bulk, surface, etc.),
        - `dimensionality` refers to the dimensionality of the system (0, 1, 2, 3).

    `type`, `dimensionality` and `representative_symmetry` are determined by
    `ModelSystem.normalize()` on the configuration in `representative_configuration`,
    which the parser states. If it is unset, they stay unset.

    Subsystems define parent-child system trees. Each entry of `sub_systems` is a
    `SubSystemEdge`, which contains the child system definition in `nested_system`;
    `get_sub_systems()` and `get_parent_system()` step over these edges, and
    `add_sub_system()` wraps a child in one. The quantities `branch_label`,
    `branch_depth`, `particle_indices`, and `bond_list` are used to define the
    parent-child tree.

    The normalization within `SystemDefinition.normalize()` proceeds in the following order:
        1. Parent System normalization
        2. Subsystem validation
        3. ChemicalFormula section creation and normalization (root, atomic systems)
    """

    normalizer_level = 0

    name = Quantity(
        type=str,
        description="""
        Any verbose naming refering to the system. Can be left empty if it is a simple
        crystal or it can be filled up. For example, an heterostructure of graphene (G) sandwiched
        in between hexagonal boron nitrides (hBN) slabs could be named 'hBN/G/hBN'.
        """,
    )

    # TODO work on improving and extending this quantity and the description
    # TODO distinguish between molecule and cluster
    type = Quantity(
        type=MEnum(
            'atom',
            'active_atom',
            'molecule',
            'cluster',
            'molecule / cluster',  # this is kept due to MatID Class0D classification
            'monomer',
            '1D',
            'surface',
            '2D',
            'bulk',
            'unavailable',
        ),
        description="""
        Type of the system (atom, bulk, surface, etc.) which is determined by the normalizer
        on the representative configuration.
        """,
    )

    dimensionality = Quantity(
        type=np.int32,
        description="""
        Dimensionality of the system: 0, 1, 2, or 3 dimensions. For atomistic systems this
        is automatically evaluated on the representative configuration by using the
        topology-scaling algorithm:

            https://doi.org/10.1103/PhysRevLett.118.106101.
        """,
    )

    representative_configuration = Quantity(
        type=Reference(SectionProxy('Configuration')),
        description="""
        Configuration on which the structure-dependent properties of this system
        definition (`type`, `dimensionality`, `representative_symmetry`) are determined.
        Stated by the parser; unset means unknown. Set on root definitions only: a
        subsystem shares the configurations of its root and is selected by
        `particle_indices`.
        """,
    )

    representative_configuration_index = Quantity(
        type=np.int32,
        description="""
        Parser input: index of the representative configuration in
        `ModelSystem.configurations`; a negative index counts from the end. Resolved
        into `representative_configuration` and cleared before normalization. Set on
        root definitions only, as `representative_configuration`.
        """,
    )

    representative_symmetry = SubSection(
        sub_section=GlobalSymmetry.m_def,
        description="""
        Symmetry of the representative configuration, determined by the normalizer.
        """,
    )

    chemical_formula = SubSection(sub_section=ChemicalFormula.m_def)

    branch_label = Quantity(
        type=str,
        description="""
        Label of the specific branch in the hierarchical `SystemDefinition` tree.
        """,
    )

    branch_depth = Quantity(
        type=np.int32,
        description="""
        Index refering to the depth of a branch in the hierarchical `SystemDefinition` tree.
        """,
    )

    particle_indices = Quantity(
        type=np.int32,
        shape=['*'],
        description="""
        Global indices of the particles that belong to this subsystem,
        counted from the root `SystemDefinition`.

        **Example (SrTiO_3 primitive cell)**
        parent particle_states   : ['Sr', 'Ti', 'O', 'O', 'O']  # → indices 0-4
        Ti-only subsystem      : particle_indices = [1]
        Ti + apical-O subsystem: particle_indices = [1, 4]
        """,
    )

    n_particles = Quantity(
        type=np.int32,
        description="""
        Number of particles in the system.
        """,
    )

    # TODO improve description and add an example
    bond_list = Quantity(
        type=np.int32,
        shape=['*', 2],
        description="""
        List of pairs of particle indices corresponding to bonded or connected sites
        (for example as defined by a force field) within this subsystem.

        For atomistic systems these indices typically refer to atoms. For other particle
        models they may refer to coarse-grained beads or other particle-like sites.
        """,
    )

    composition_formula = Quantity(
        type=str,
        description="""
        The overall composition of the system with respect to its subsystems.
        The syntax for a system composed of X and Y with x and y components of each,
        respectively, is X(x)Y(y). At the deepest branch in the hierarchy, the
        composition_formula is expressed in terms of the resolved particle labels.

        Example: A system composed of 3 water molecules with the following hierarchy

                                TotalSystem
                                    |
                                group_H2O
                                |   |   |
                               H2O H2O H2O

        has the following compositional formulas at each branch:

            branch 0, index 0: "Total_System" composition_formula = group_H2O(1)
            branch 1, index 0: "group_H2O"    composition_formula = H2O(3)
            branch 2, index 0: "H2O"          composition_formula = H(2)O(1)
        """,
    )

    total_charge = Quantity(
        type=np.int32,
        description="""
        Total charge of the system.
        """,
    )

    total_spin_multiplicity = Quantity(
        type=strictly_positive_int(),
        description="""
        Spin multiplicity **2S+1** of the total system.

        Here S is the total spin quantum number, so the value describes the system-level
        total electronic state and is always a strictly positive integer:

            singlet → 1, doublet → 2, triplet → 3
        """,
    )

    periodic_boundary_conditions = Quantity(
        type=bool,
        shape=[3],
        description="""
        Denotes whether periodic boundary conditions are applied. Runs over each axis.
        Applies to every configuration that references this system definition; those
        configurations need `lattice_vectors`.
        """,
    )

    electronic_state = SubSection(
        section_def=ElectronicState.m_def,
        description="""
        Electronic state of the system, e.g., the electronic structure information.
        This is a starting point for navigating the electronic hierarchy.
        """,
    )

    particle_states = SubSection(
        section_def=ParticleState.m_def,
        repeats=True,
        description="""
        Particle state for each particle comprising the system.
        This is a list of `n_particles` elements and the order matches that of `positions`
        in every configuration that references this system definition.

            Example
            -------
            A water molecule (H₂O):

                positions       : [[…], […], […]]      # 3 atoms
                particle_states :
                    [0] AtomState(H)
                    [1] AtomState(H)
                    [2] AtomState(O)
        """,
    )

    sub_systems = SubSection(
        sub_section=SectionProxy('SubSystemEdge'),
        repeats=True,
        description="""
        The subsystems of this system definition, each contained in a `SubSystemEdge`.
        """,
    )

    def __init__(self, m_def: 'Section' = None, m_context: 'Context' = None, **kwargs):
        super().__init__(m_def, m_context, **kwargs)
        self._cache: dict[str, Any] = {}

    # TODO this could be wrong if executed before normalization
    def is_atomic(self) -> bool:
        """
        Determine if the system can be classified as "atomic".

        Criterion:
          - All relevant particle states must be `AtomState`.
          - For subsystems, "relevant" means the root-system particle states
            referenced by `particle_indices`.

        Example usages:
          - Gate downstream atom-specific functionality such as ASE conversion,
            MatID classification, and symmetry analysis.
        Returns:
            bool: True if all relevant particle states are `AtomState`, False otherwise.
        """

        if self._cache.get('is_atomic') is not None:
            return self._cache['is_atomic']

        particle_states: list[ParticleState] = []
        if self.is_root_system():
            particle_states = list(self.particle_states)
        else:
            root = self.get_root_system()
            if self.particle_indices is not None:
                try:
                    particle_states = [
                        root.particle_states[i] for i in self.particle_indices
                    ]
                except Exception:
                    particle_states = []

        is_atomic = bool(particle_states) and all(
            isinstance(particle_state, AtomState) for particle_state in particle_states
        )

        self._cache['is_atomic'] = is_atomic
        return is_atomic

    def get_symbols_without_ghost_atoms(self) -> list[str]:
        """Filter out ghost atoms to make chemical formula.
        TODO: do same for subsystems.
        """
        if self._cache.get('symbols_without_ghost_atoms') is not None:
            return self._cache['symbols_without_ghost_atoms']

        symbols = self.get_symbols()
        if symbols and self.is_root_system():
            symbols = [
                s
                for s, ps in zip(symbols, self.particle_states, strict=True)
                if not (isinstance(ps, AtomState) and s == 'X')
            ]

        self._cache['symbols_without_ghost_atoms'] = symbols
        return symbols

    def get_symbols(self) -> list[str]:
        """
        Access to particle label tokens, irrespective of specific child class.

        For atomic systems these must be chemical symbols. For coarse-grained
        or generic particle states they may instead be bead symbols or generic labels.

        Returns [] if any particle lacks a usable label/symbol.
        """
        if self._cache.get('symbols') is not None:
            return self._cache['symbols']

        # root
        symbols: list[str] = []
        if self.is_root_system():
            symbols = [ps.get_label() for ps in self.particle_states]
            if not self.particle_states or None in symbols:
                symbols = []
            self._cache['symbols'] = symbols

            return symbols

        # child: slice the labels from root with particle_indices
        root = self.get_root_system()
        root_syms = root.get_symbols()
        if not root_syms or self.particle_indices is None:
            symbols = []
        # Validate indices: must be ints and 0 <= i < len(root_syms)
        elif any(i < 0 or i >= len(root_syms) for i in self.particle_indices):
            symbols = []
        else:
            try:
                symbols = [root_syms[i] for i in self.particle_indices]
            except Exception:
                symbols = []

        self._cache['symbols'] = symbols
        return symbols

    def resolve_system_type_and_dimensionality(
        self, ase_atoms: ase.Atoms, logger: 'BoundLogger'
    ) -> tuple[str, int]:
        """
        Resolves the `SystemDefinition.type` and `SystemDefinition.dimensionality` using `MatID` classification analyzer:

            - https://singroup.github.io/matid/tutorials/classification.html

        Args:
            ase.Atoms: The ASE Atoms structure to analyse.
        Returns:
            system_type, dimensionality (tuple[str]): The system type and dimensionality as determined by MatID.
        """
        classification = None
        system_type, dimensionality = self.type, self.dimensionality
        if len(ase_atoms) <= configuration.limit_system_type_classification:
            try:
                classifier = Classifier(
                    radii='covalent',
                    cluster_threshold=configuration.cluster_threshold,
                )
                classification = classifier.classify(input_system=ase_atoms)
            except Exception as e:
                logger.warning(
                    'MatID system classification failed.', exc_info=e, error=str(e)
                )
                return system_type, dimensionality

            if isinstance(classification, Class3D):
                system_type = 'bulk'
                dimensionality = 3
            elif isinstance(classification, Atom):
                system_type = 'atom'
                dimensionality = 0
            elif isinstance(classification, Class0D):
                system_type = 'molecule / cluster'
                dimensionality = 0
            elif isinstance(classification, Class1D):
                system_type = '1D'
                dimensionality = 1
            elif isinstance(classification, Surface):
                system_type = 'surface'
                dimensionality = 2
            elif isinstance(classification, Class2D | Material2D):
                system_type = '2D'
                dimensionality = 2
        else:
            logger.info(
                'SystemDefinition.type and dimensionality analysis not run due to large system size.'
            )

        return system_type, dimensionality

    def _validate_subsystem(self, logger: 'BoundLogger') -> None:
        """ """

        if self.is_root_system():
            return

        if self.particle_indices is None:
            logger.warning(
                'Cannot validate SystemDefinition subsystem without particle_indices.'
            )
            return

        parent = self.get_parent_system()
        if parent.is_root_system():
            n_particles = parent.n_particles or len(parent.particle_states)
            if not n_particles:
                logger.error(
                    'Cannot validate SystemDefinition subsystem without the root particle count.'
                )
                return

            assert all(0 <= i < n_particles for i in self.particle_indices), (
                'Invalid particle_indices in SystemDefinition subsystem.'
            )
            return

        if parent.particle_indices is None:
            logger.error(
                'Cannot validate SystemDefinition subsystem without parent particle_indices.'
            )
            return

        assert all(pi in parent.particle_indices for pi in self.particle_indices), (
            'Invalid particle_indices in SystemDefinition subsystem.'
        )

        # TODO logger.warning or logger.error in each case?

    def normalize(self, archive: 'EntryArchive', logger: 'BoundLogger') -> None:
        """
        Tasks executed:

        - Validate the subsystem
        - Create chemical formulas
        """

        super().normalize(archive, logger)

        # Validate the SystemDefinition subsystem
        self._validate_subsystem(logger)
        if not self.is_root_system():
            return

        ## ATOMIC NORMALIZATION
        if not self.is_atomic():
            return

        # Create and normalize ChemicalFormula section
        if atom_labels := self.get_symbols_without_ghost_atoms():
            sec_chemical_formula = self.m_create(ChemicalFormula)
            sec_chemical_formula.resolve_chemical_formulas(
                Formula(formula=''.join(atom_labels))
            )

    def get_sub_systems(self) -> list['SystemDefinition']:
        """
        Return the child system definitions, stepping over the `SubSystemEdge` sections
        in `sub_systems`. Edges without a `nested_system` are skipped.
        """
        return [
            edge.nested_system
            for edge in self.sub_systems
            if edge.nested_system is not None
        ]

    def get_parent_system(self) -> 'SystemDefinition | None':
        """
        Return the system definition that contains this one, stepping over the
        `SubSystemEdge` in between, or `None` for a root system definition.
        Prefer an ``isinstance`` check; fall back to comparing ``m_def`` to handle
        proxy/wrapper parents that still expose a SystemDefinition definition.
        """
        parent = self.m_parent
        if isinstance(parent, SubSystemEdge):
            parent = parent.m_parent
        if parent is not None and (
            isinstance(parent, SystemDefinition)
            or parent.m_def is SystemDefinition.m_def
        ):
            return parent
        return None

    def add_sub_system(
        self, child: 'SystemDefinition', **edge: 'Any'
    ) -> 'SystemDefinition':
        """
        Append `child` as a subsystem, contained in a new `SubSystemEdge`.

        Args:
            child: The child system definition.
            **edge: Quantities of the edge, e.g. `name`.

        Returns:
            The child, so that calls can descend the tree.
        """
        sub_system = SubSystemEdge(**edge)
        sub_system.nested_system = child
        self.sub_systems.append(sub_system)
        return child

    def is_root_system(self) -> bool:
        """
        True if this node has no parent system definition (see `get_parent_system`).
        """
        return self.get_parent_system() is None

    def get_root_system(self) -> 'SystemDefinition':
        """
        Walk up through parents until reaching the root. Detect and fail on cycles.

        Returns
        -------
        SystemDefinition
            The root system.

        Raises
        ------
        RuntimeError
            If a cycle is detected in the parent chain.
        """
        node = self
        seen = {id(node)}

        while not node.is_root_system():
            parent = node.get_parent_system()
            if parent is None:
                break
            if id(parent) in seen:
                raise RuntimeError('Cycle detected in SystemDefinition parent chain.')
            seen.add(id(parent))
            node = parent

        return node

    # functions for working with molecules
    def get_bond_list(self) -> np.ndarray:
        """
        Retrieves the bond list for this subsystem by filtering the root bond_list
        using the subsystem's `particle_indices`. The bond indices remain in root-level
        coordinates (no reindexing).

        Args:
            set_local (bool): If True, sets `self.bond_list` to the filtered bonds.

        Returns:
            np.ndarray: Filtered bond list for this subsystem (root-level indices).
        """
        if self._cache.get('bond_list') is not None:
            return self._cache['bond_list']

        bond_list: np.ndarray = np.empty((0, 2), dtype=np.int32)
        # root
        if self.is_root_system():
            bond_list = self.bond_list if self.bond_list is not None else bond_list
            self._cache['bond_list'] = bond_list

            return bond_list

        # child
        root = self.get_root_system()
        if self.particle_indices is None or root.bond_list is None:
            return bond_list

        idx: np.ndarray = (
            np.asarray(self.particle_indices, dtype=np.int32).ravel()
            if self.particle_indices is not None
            else np.empty(0, dtype=np.int32)
        )

        mask = np.isin(root.bond_list, idx).all(axis=1)
        root_bonds_temp = np.asarray(root.bond_list, dtype=np.int32).reshape(-1, 2)
        root_bonds: np.ndarray = root_bonds_temp.astype(np.int32)
        filtered_bonds: np.ndarray = root_bonds[mask].astype(np.int32)
        bond_list = np.unique(filtered_bonds, axis=0).astype(np.int32)
        self._cache['bond_list'] = bond_list

        return bond_list

    def is_molecule(self) -> bool:
        """
        Checks if the current subsystem forms a contiguous and isolated molecule:
        - All particles are connected (single connected component).
        - No bonds connect particles inside this subsystem to particles outside it.

        Returns:
            bool: True if the subsystem is an isolated molecule, False otherwise.
        """
        import networkx as nx

        # Internal bonds for this subsystem
        bonds = self.get_bond_list()

        # Handle case: no bonds
        if bonds.size == 0:
            return False

        # Determine particle indices (fallback to range if None)
        particle_indices = self.particle_indices
        if particle_indices is None:
            n_particles = self.n_particles or len(self.particle_states)
            particle_indices = np.arange(n_particles, dtype=np.int32)

        # --- 1. Connectivity check ---
        graph: nx.Graph = nx.Graph()
        graph.add_nodes_from(particle_indices)
        graph.add_edges_from(bonds)

        if not nx.is_connected(graph):
            return False

        # --- 2. Isolation check: ensure no bonds cross subsystem boundary ---
        root = self.get_root_system()
        if root.bond_list is not None:
            indices_set = set(particle_indices.tolist())
            for i, j in root.bond_list:
                # If exactly one endpoint is inside → cross-boundary bond
                if (i in indices_set) ^ (j in indices_set):
                    return False

        return True


class SubSystemEdge(NestedSubSystem):
    """
    A subsystem of a `SystemDefinition`: the BaseSections v2 `NestedSubSystem` whose
    `nested_system` contains the child system definition.

    Use `SystemDefinition.add_sub_system()` to create one, and
    `SystemDefinition.get_sub_systems()` to read the children.
    """

    nested_system = SubSection(
        sub_section=SystemDefinition.m_def,
        description="""
        The child system definition.
        """,
    )


class Configuration(ArchiveSection):  # FastVaryingModel
    """
    One stored structure of the simulation, typically one frame of a trajectory or one
    step of an optimization: the particle positions and velocities, and the cell.

    A configuration varies quickly compared to the system definition it references in
    `system_definition`, which holds the identity of its particles.
    """

    normalizer_level = 0

    step = Quantity(
        type=np.int32,
        description="""
        Source step number of this configuration, e.g. the MD integration step or the
        geometry-optimization iteration. Leave unset when unknown.
        """,
    )

    system_definition = Quantity(
        type=Reference(SystemDefinition.m_def),
        description="""
        System definition holding the identity of the particles of this configuration.
        The particle order of `positions`, `velocities` and `fractional_coordinates` is
        the order of `particle_states` in the referenced system definition, which is a
        root system definition of the same `ModelSystem`; subsystems select their
        particles through `particle_indices`. Stated by the parser; unset means unknown.
        """,
    )

    system_definition_index = Quantity(
        type=np.int32,
        description="""
        Parser input: index of the system definition in `ModelSystem.system_definitions`;
        a negative index counts from the end. Resolved into `system_definition` and
        cleared before normalization.
        """,
    )

    positions = Quantity(
        type=np.float64,
        shape=['*', 3],
        unit='meter',
        description="""
        Cartesian coordinates of all particles in the configuration. Values are expressed in
        an implicit Cartesian coordinate system with axes ordered as (x, y, z). The orientation
        of this frame is determined by the simulation code or parser that generates the data.
        Particles are in the order of `particle_states` in the referenced `system_definition`;
        subsystems of that system definition reference these positions via particle_indices.
        """,
    )

    velocities = Quantity(
        type=np.float64,
        shape=['*', 3],
        unit='meter / second',
        description="""
        Velocities of the particles: I.e., the change in cartesian coordinates of the
        particle position with time.
        """,
    )

    coordinates_system = Quantity(
        type=MEnum('cartesian', 'cylindrical', 'spherical', 'ellipsoidal', 'polar'),
        default='cartesian',
        description="""
        Coordinate system convention used to interpret the positions quantity. Defaults to 'cartesian',
        which is used in practice for almost all simulation data.

        For 'cartesian', positions and lattice_vectors are expressed in an implicit Cartesian frame (x, y, z).

        | name       | description | dimensionalities | coordinates |
        |------------|-------------|------------------|-------------|
        | cartesian  | implicit Cartesian coordinate system | 1, 2, 3 | x, y, z |
        | cylindrical| cylindrical symmetry | 3 | r, theta, z |
        | spherical  | spherical symmetry | 3 | r, theta, phi |
        | ellipsoidal| spherically elongated system | 3 | r, theta, phi |
        | polar      | spherical symmetry | 2 | r, theta |
        """,
    )  # ? in practice we use cartesian only...

    # TODO: in the future, we may need to disambiguate between "basis vectors of the reference frame" and "lattice vectors"
    # in cases where the terminology could be confusing. The lattice vectors define the periodic cell,
    # while the reference frame basis vectors (x, y, z) are implicit and not stored.
    lattice_vectors = Quantity(
        type=np.float64,
        shape=[3, 3],
        unit='meter',
        description="""
        Lattice vectors of the simulated cell, stored as a 3x3 matrix where each row is a lattice vector.
        The first index runs over each lattice vector (a, b, c). The second index runs over the
        implicit Cartesian coordinate system (x, y, z), the same frame used for positions.
        """,
    )

    volume = Quantity(
        type=np.float64,
        unit='meter ** 3',
        description="""
        Volume of a 3D real space entity.
        """,
    )

    area = Quantity(
        type=np.float64,
        unit='meter ** 2',
        description="""
        Area of a 2D real space entity.
        """,
    )

    length = Quantity(
        type=np.float64,
        unit='meter',
        description="""
        Total length of a 1D real space entity.
        """,
    )

    boundary_area = Quantity(
        type=np.float64,
        unit='meter ** 2',
        description="""
        Surface area of a 3D real space entity.
        """,
    )

    boundary_length = Quantity(
        type=np.float64,
        unit='meter',
        description="""
        Length of the boundary of a 2D real space entity.
        """,
    )

    fractional_coordinates = (
        Quantity(  # TODO rename to fractional_positions for consistency
            type=np.float64,
            shape=['*', 3],
            description="""
            Fractional coordinates of all atoms in the configuration with respect to the lattice vectors.
            Values typically range from 0 to 1 within the unit cell, though atoms may lie outside
            this range in non-periodic directions or due to wrapping conventions.
        """,
        )
    )

    local_symmetry = SubSection(sub_section='LocalSymmetry')

    parsed_symmetry = SubSection(
        sub_section=GlobalSymmetry.m_def,
        description="""
        Symmetry of this configuration as reported by the simulation code. Not normalized.
        """,
    )

    def compute_fractional_coordinates(
        self,
        positions: np.ndarray | None = None,
        lattice_vectors: np.ndarray | None = None,
    ) -> np.ndarray | None:
        """
        Compute fractional coordinates from Cartesian positions and lattice vectors
        by solving: fractional = positions @ inv(lattice_vectors.T)

        Args:
            `positions`: Cartesian positions in the implicit frame (N x 3 array). If `None`, uses self.positions.
            `lattice_vectors`: Lattice vectors as 3x3 matrix (rows are vectors a,b,c). If `None`, uses self.lattice_vectors.

        Returns:
            Fractional coordinates (N x 3 array) or `None` if computation fails.
        """
        # TODO: Extend support to 2D and 1D systems by handling reduced-dimension lattice vectors appropriately.
        # Use instance attributes if not provided
        if positions is None:
            if self.positions is None:
                return None
            positions = (
                self.positions.magnitude
                if hasattr(self.positions, 'magnitude')
                else self.positions
            )

        if lattice_vectors is None:
            if self.lattice_vectors is None:
                return None
            lattice_vectors = (
                self.lattice_vectors.magnitude
                if hasattr(self.lattice_vectors, 'magnitude')
                else self.lattice_vectors
            )

        # Check for degenerate cell  #? move to a separate utility function
        try:
            cell_volume = np.linalg.det(lattice_vectors)
            # Use a relative threshold instead of absolute since values can be in different units
            if abs(cell_volume) < 1e-50:
                return None

            # Compute fractional coordinates: fractional = positions @ inv(lattice_vectors)
            # This solves: positions = fractional @ lattice_vectors
            # (lattice_vectors rows are the basis vectors a, b, c)
            inv_lattice = np.linalg.inv(lattice_vectors)
            fractional = positions @ inv_lattice

            return fractional
        except (np.linalg.LinAlgError, ValueError):
            return None

    @log
    def to_structure_tuple(self) -> tuple[list, list, list] | None:
        """
        Build the ``(cell, scaled_positions, atomic_numbers)`` tuple consumed by
        spglib and SeeKpath directly from the schema, without an ASE round-trip.

        The cell (in angstrom) is the configuration's ``lattice_vectors``.
        Positions are the Cartesian ``positions`` expressed in fractional
        coordinates of that cell. Returns ``None`` if the labels are not all valid
        chemical symbols, the cell or positions are missing, or conversion fails.

        Args:
            logger: Logger used for extraction and conversion diagnostics.
        """
        logger = self.to_structure_tuple.__annotations__['logger']
        atomic_numbers, positions, lattice_vectors, _ = (
            self.extract_cartesian_structure(logger=logger)
        )
        if atomic_numbers is None or positions is None or lattice_vectors is None:
            return None
        scaled_positions = np.linalg.solve(lattice_vectors.T, positions.T).T
        return lattice_vectors.tolist(), scaled_positions.tolist(), atomic_numbers

    @log(default=(None, None, None, None))
    def extract_cartesian_structure(
        self,
        return_symbols: bool = False,
    ) -> tuple[list, list, list, list] | tuple[None, None, None, None]:
        """Extract structural information for ASE (to_ase_atoms), spglib, and SeeKpath.

        Args:
            return_symbols: Return chemical symbols when true and atomic numbers otherwise (default).
            logger: Logger used when extracting the structure.

        This method is intentionally atom-specific. It requires resolved particle labels
        to be valid chemical symbols and is therefore only suitable for `AtomState`-based
        systems.

        Returns:
            The tuple ``(labels, positions, lattice_vectors, pbc)``, where labels
            are chemical symbols or atomic numbers according to ``return_symbols``.
            Positions and lattice vectors are expressed in angstroms.
            Missing or empty lattice vectors are returned as ``None``.
            Missing or empty periodic boundary conditions default to ``[False, False, False]``.
            Missing or invalid chemical symbols, missing positions, and extraction
            exceptions are logged and return ``(None, None, None, None)`` by default.

        Uses:
          - particle_states of the system definition to obtain chemical symbols for ASE
            conversion; all resolved labels must be valid element symbols
          - positions and lattice vectors of this configuration
          - periodic boundary conditions of its system definition
        """
        DEFAULT_PBC = [False, False, False]
        RETURN_NONE = (None, None, None, None)

        logger = self.extract_cartesian_structure.__annotations__['logger']

        definition = self.system_definition
        if definition is None:
            logger.error('Cannot extract structure without a system definition.')
            return RETURN_NONE

        # symbols
        chemical_symbols = definition.get_symbols()
        if not chemical_symbols:
            logger.error('Cannot extract structure without chemical symbols.')
            return RETURN_NONE
        try:
            atomic_numbers = symbols2numbers(chemical_symbols)
        except KeyError:
            logger.error(
                'Cannot extract structure: resolved labels are not all valid chemical symbols.'
            )
            return RETURN_NONE

        # Check that positions have been set on the Configuration
        if self.positions is None:
            logger.error('Configuration.positions is not defined.')
            return RETURN_NONE
        else:
            positions = self.positions.to('angstrom').magnitude

        # lattice vectors and PBC
        if definition.periodic_boundary_conditions is not None:
            pbc = definition.periodic_boundary_conditions
        else:
            pbc = DEFAULT_PBC

        if self.lattice_vectors is not None:
            lattice_vectors = self.lattice_vectors.to('angstrom').magnitude
        else:
            logger.info('No lattice_vectors found in the configuration.')
            lattice_vectors = None

        # Metainfo can store unset geometry as empty arrays.
        if len(pbc) == 0:
            pbc = DEFAULT_PBC
        if lattice_vectors is not None and lattice_vectors.size == 0:
            lattice_vectors = None

        labels = chemical_symbols if return_symbols else atomic_numbers
        return labels, positions, lattice_vectors, pbc

    @log
    def to_ase_atoms(self) -> 'ase.Atoms | None':
        """
        Generate an ASE `Atoms` object from an atomistic configuration and its system definition.

        Uses ``extract_cartesian_structure()`` to obtain the geometry and symbols.
        See its docstrings for details on the fields used.

        Args:
            logger: Logger used when extracting the structure.

        Returns:
            An ASE ``Atoms`` object, or ``None`` if structure extraction fails.
        """
        logger = self.to_ase_atoms.__annotations__['logger']
        chemical_symbols, positions, lattice_vectors, pbc = (
            self.extract_cartesian_structure(return_symbols=True, logger=logger)
        )
        if chemical_symbols is None or positions is None:
            return None
        ase_atoms = ase.Atoms(symbols=chemical_symbols)
        ase_atoms.set_pbc(pbc=pbc)
        if lattice_vectors is not None:
            ase_atoms.set_cell(lattice_vectors)
        ase_atoms.set_positions(positions)
        return ase_atoms

    def _generate_comparer(self):
        if self.positions is None:
            return []
        # Create a list of HashedPositions for each atom's coordinates
        return [HashedPositions(pos) for pos in self.positions]

    def is_equal_structure(self, other: 'Configuration') -> bool:
        return set(self._generate_comparer()) == set(other._generate_comparer())

    def is_lt_structure(self, other: 'Configuration') -> bool:
        return set(self._generate_comparer()) < set(other._generate_comparer())

    def is_le_structure(self, other: 'Configuration') -> bool:
        return set(self._generate_comparer()) <= set(other._generate_comparer())

    def is_gt_structure(self, other: 'Configuration') -> bool:
        return set(self._generate_comparer()) > set(other._generate_comparer())

    def is_ge_structure(self, other: 'Configuration') -> bool:
        return set(self._generate_comparer()) >= set(other._generate_comparer())

    def is_ne_structure(self, other: 'Configuration') -> bool:
        return not self.is_equal_structure(other)


class ModelSystem(ArchiveSection):
    """
    Container of the structures of one simulated system.

    It holds the system definitions (identity of the particles, slowly varying) and the
    configurations (positions and cell of each stored structure, quickly varying). Each
    configuration references its system definition, and `representative_configuration`
    names the configuration that stands for the entry. All links are stated by the
    parser; an unset link means unknown.

    Example: a grand-canonical run at constant pressure, where one particle is inserted
    at step 200 and the cell changes every step, has two system definitions (64 and 65
    particles) and one configuration per stored step, each referencing the system
    definition with its particle count.
    """

    system_definitions = SubSection(
        sub_section=SystemDefinition.m_def,
        repeats=True,
        description="""
        Identities of the simulated particles. A run whose composition does not change has one.
        """,
    )

    configurations = SubSection(
        sub_section=Configuration.m_def,
        repeats=True,
        description="""
        Stored structures, typically one per saved frame or optimization step.
        """,
    )

    representative_configuration = Quantity(
        type=Reference(Configuration.m_def),
        description="""
        Configuration that stands for the entry, e.g. in search and on the material page.
        Stated by the parser; unset means unknown.
        """,
    )

    representative_configuration_index = Quantity(
        type=np.int32,
        description="""
        Parser input: index of the representative configuration in `configurations`; a
        negative index counts from the end (`-1` is the last). Resolved into
        `representative_configuration` and cleared before normalization.
        """,
    )

    def normalize(self, archive: 'EntryArchive', logger: 'BoundLogger') -> None:
        """
        Tasks executed:

        - Unset the link indices (`system_definition_index`,
          `representative_configuration_index`) the parser left unresolved; the
          references are left as stated.
        - Check the integrity of the links the parser states: every configuration has a
          system definition, every root system definition with configurations and the
          container have a representative configuration, a definition's representative
          is one of its own configurations, a configuration's system definition is a root
          definition, no link points outside this container, and every link can be
          resolved.
          Each kind of damage is logged once as an error, and a damaged link is not used.
        - Check the consistency of each configuration with its system definition:
          the number of positions against the number of particles (an error), and
          periodic boundary conditions against the presence of lattice vectors (a
          warning).
        - For each atomic system definition with an intact representative
          configuration, derive `type`, `dimensionality` and `representative_symmetry`
          from it, and add the local symmetry to that configuration.

        Both lists are normalized before this container, so the representative
        configurations are final here, and every write stays within this container.
        """
        super().normalize(archive, logger)

        # The parser resolves the link indices into references before normalization; an
        # index still set means it did not, so it is reported and unset.
        unresolved: set[str] = set()
        for config_section in self.configurations:
            if config_section.system_definition_index is not None:
                unresolved.add('Configuration.system_definition_index')
                config_section.system_definition_index = None
        # Subsystems included: they should not carry the index, but one that does is
        # reported and unset as well.
        sections: list = [self]
        pending = list(self.system_definitions)
        while pending:
            definition = pending.pop()
            sections.append(definition)
            pending.extend(definition.get_sub_systems())
        for section in sections:
            if section.representative_configuration_index is not None:
                unresolved.add(
                    f'{section.m_def.name}.representative_configuration_index'
                )
                section.representative_configuration_index = None
        if unresolved:
            logger.error(
                'Link indices still set at normalization were unset; their references are left as stated.',
                indices=sorted(unresolved),
            )

        # The parser states the links; normalization only checks them. Link targets
        # read back from a stored archive are proxies, so they are compared through
        # `m_resolved()`, the section they were resolved to; a proxy that cannot be
        # resolved gives None.
        def resolved(target):
            if target is None:
                return None
            try:
                return target.m_resolved()
            except MetainfoReferenceError:
                return None

        unresolvable: list[str] = []
        definition_ids = {id(definition) for definition in self.system_definitions}
        configuration_ids = {id(config) for config in self.configurations}
        outside: list[str] = []
        without_definition: list[int] = []
        count_mismatch: list[int] = []
        missing_cell: list[int] = []
        for index, config_section in enumerate(self.configurations):
            definition = config_section.system_definition
            if definition is None:
                without_definition.append(index)
                continue
            definition = resolved(definition)
            if definition is None:
                unresolvable.append(f'configurations[{index}].system_definition')
                continue
            if id(definition) not in definition_ids:
                outside.append(f'configurations[{index}].system_definition')
                continue
            n_particles = definition.n_particles or len(definition.particle_states)
            if (
                config_section.positions is not None
                and n_particles
                and len(config_section.positions) != n_particles
            ):
                count_mismatch.append(index)
            if definition.periodic_boundary_conditions is not None and any(
                definition.periodic_boundary_conditions
            ):
                if (
                    config_section.lattice_vectors is None
                    or config_section.lattice_vectors.size == 0
                ):
                    missing_cell.append(index)

        without_representative: list[int] = []
        foreign_representative: list[int] = []
        intact: list[tuple[SystemDefinition, Configuration]] = []
        damaged_ids = {
            id(self.configurations[index]) for index in count_mismatch + missing_cell
        }
        for index, definition in enumerate(self.system_definitions):
            representative = definition.representative_configuration
            if representative is None:
                if any(
                    resolved(config.system_definition) is definition
                    for config in self.configurations
                ):
                    without_representative.append(index)
                continue
            representative = resolved(representative)
            if representative is None:
                unresolvable.append(
                    f'system_definitions[{index}].representative_configuration'
                )
                continue
            if id(representative) not in configuration_ids:
                outside.append(
                    f'system_definitions[{index}].representative_configuration'
                )
                continue
            if resolved(representative.system_definition) is not definition:
                foreign_representative.append(index)
                continue
            if id(representative) not in damaged_ids:
                intact.append((definition, representative))

        if self.representative_configuration is not None:
            container_representative = resolved(self.representative_configuration)
            if container_representative is None:
                unresolvable.append('representative_configuration')
            elif id(container_representative) not in configuration_ids:
                outside.append('representative_configuration')
        elif self.configurations:
            logger.error(
                'ModelSystem with configurations but no representative_configuration.'
            )

        if without_definition:
            logger.error(
                'Configurations without a system_definition.',
                configurations=without_definition,
            )
        if without_representative:
            logger.error(
                'System definitions with configurations but no representative_configuration.',
                system_definitions=without_representative,
            )
        if foreign_representative:
            logger.error(
                'System definitions whose representative_configuration belongs to another system definition.',
                system_definitions=foreign_representative,
            )
        if unresolvable:
            logger.error('Links that cannot be resolved.', links=unresolvable)
        if outside:
            logger.error(
                'Links pointing outside the configurations and root system definitions of this ModelSystem.',
                links=outside,
            )
        if count_mismatch:
            logger.error(
                'Configurations whose number of positions differs from the particle count of their system definition.',
                configurations=count_mismatch,
            )
        if missing_cell:
            logger.warning(
                'Configurations without lattice_vectors whose system definition sets periodic boundary conditions.',
                configurations=missing_cell,
            )

        for definition, representative in intact:
            if definition.is_atomic():
                self.normalize_representative(definition, representative, logger)

    def normalize_representative(
        self,
        definition: SystemDefinition,
        representative: Configuration,
        logger: 'BoundLogger',
    ) -> None:
        """
        Derive the structure-dependent properties of a system definition from its
        representative configuration.

        Sets `type` and `dimensionality` on the system definition and, for bulk systems,
        its `representative_symmetry`, and adds the `local_symmetry` to the configuration.

        Args:
            definition: The system definition to complete.
            representative: Its representative configuration, within this container.
            logger: The logger to log messages.
        """
        # Generate ASE Atoms object from the representative configuration
        ase_atoms = representative.to_ase_atoms(logger=logger)
        if ase_atoms is None:
            logger.error(
                'Could not generate ASE Atoms from the representative configuration.'
            )
            return

        # Resolve system type and dimensionality using ASE atoms
        definition.type, definition.dimensionality = (
            definition.resolve_system_type_and_dimensionality(ase_atoms, logger)
        )

        # Create the Symmetry section
        if definition.type == 'bulk' and definition.representative_symmetry is None:
            symmetry = GlobalCrystalSymmetry()
            definition.representative_symmetry = symmetry
            # The primitive and conventional cells returned here are by-products of the
            # same symmetry analysis, but the layout has no place for them, so they are
            # discarded. Readers that need them (e.g., structures in `results`) have to
            # run the analysis again on the representative configuration.
            _primitive_cell, _conventional_cell = symmetry.resolve_bulk_symmetry(
                configuration_section=representative, logger=logger
            )

    @log
    @staticmethod
    def from_ase_atoms(ase_atoms: ase.Atoms) -> 'ModelSystem':
        """
        Creates a clean ModelSystem from an ASE Atoms object: one system definition, one
        configuration referencing it, and that configuration as the representative.
        Can be called from the class, without instantiating first.

        The function maps the following ASE properties:
        - Particle states: chemical symbols, atomic numbers, initial charges, tags as labels
          (system definition)
        - Periodic boundary conditions (system definition)
        - Positions: Cartesian and fractional coordinates (configuration)
        - Cell data: lattice vectors (configuration)
        - Geometric extents: volume (3D), area (2D), or length (1D) based on dimensionality
          (configuration)
        - Dynamics: velocities (if available) (configuration)

        The returned ModelSystem is NOT normalized and contains no derived data.

        Args:
            ase_atoms: The ASE Atoms object to convert

        Returns:
            ModelSystem: A clean ModelSystem with basic particle and cell data (not normalized)
        """

        logger = ModelSystem.from_ase_atoms.__annotations__['logger']
        model_system = ModelSystem()
        definition = SystemDefinition()
        config_section = Configuration()
        model_system.system_definitions.append(definition)
        model_system.configurations.append(config_section)
        config_section.system_definition = definition
        definition.representative_configuration = config_section
        model_system.representative_configuration = config_section

        # Get ASE arrays for additional properties
        has_initial_charges = ase_atoms.has('initial_charges')
        has_tags = ase_atoms.has('tags')
        has_velocities = ase_atoms.has('momenta') or hasattr(ase_atoms, '_velocities')

        # Add particle states from ASE atoms with additional properties
        for i, (symbol, atomic_number) in enumerate(
            zip(ase_atoms.get_chemical_symbols(), ase_atoms.get_atomic_numbers())
        ):
            state = AtomState(chemical_symbol=symbol, atomic_number=atomic_number)

            # Map initial charges if available
            if has_initial_charges:
                try:
                    initial_charges = ase_atoms.get_initial_charges()
                    if len(initial_charges) > i:
                        # Convert to integer charge (round to nearest integer)
                        charge = int(round(initial_charges[i]))
                        if charge != 0:  # Only set non-zero charges
                            state.charge = charge
                except Exception as e:
                    logger.debug('Could not map initial charges', error=str(e))

            # Map tags as labels if available
            if has_tags:
                try:
                    tags = ase_atoms.get_tags()
                    if len(tags) > i and tags[i] != 0:  # Only set non-zero tags
                        state.label = f'{symbol}_{tags[i]}'
                except Exception as e:
                    logger.debug('Could not map tags', error=str(e))

            definition.particle_states.append(state)

        # Set positions
        positions = ase_atoms.get_positions()
        if not positions.tolist():
            logger.debug('ASE Atoms has no positions.')

        config_section.positions = positions * ureg('angstrom')
        definition.n_particles = len(config_section.positions)

        # Set cell information: lattice on the configuration, PBC on the system definition
        cell = ase_atoms.get_cell()
        pbc = ase_atoms.get_pbc()
        config_section.lattice_vectors = ase.geometry.complete_cell(cell) * ureg(
            'angstrom'
        )
        definition.periodic_boundary_conditions = pbc

        # Set fractional coordinates if we have a proper cell
        try:
            if cell.volume > 1e-10:  # Check for non-degenerate cell
                scaled_positions = ase_atoms.get_scaled_positions()
                config_section.fractional_coordinates = scaled_positions
        except Exception as e:
            logger.debug('Could not compute fractional coordinates', error=str(e))

        # Set volume/area/length based on dimensionality and cell structure
        try:
            cell = ase_atoms.get_cell()
            pbc = ase_atoms.get_pbc()

            # Count non-degenerate lattice vectors
            lattice_vectors = [v for v in cell if np.linalg.norm(v) > 1e-10]
            n_lattice_vectors = len(lattice_vectors)
            n_periodic_dims = sum(pbc)

            if n_lattice_vectors >= 3 and n_periodic_dims >= 3:
                # True 3D system - use volume
                volume = ase_atoms.get_volume()
                if volume > 1e-10:  # Check for reasonable volume
                    config_section.volume = volume * ureg('angstrom**3')
            elif n_lattice_vectors >= 3 and n_periodic_dims == 2:
                # 2D system with vacuum - still use volume (includes vacuum)
                volume = ase_atoms.get_volume()
                if volume > 1e-10:
                    config_section.volume = volume * ureg('angstrom**3')
            elif n_lattice_vectors >= 3 and n_periodic_dims == 1:
                # 1D system with vacuum - still use volume (includes vacuum)
                volume = ase_atoms.get_volume()
                if volume > 1e-10:
                    config_section.volume = volume * ureg('angstrom**3')
            elif n_lattice_vectors == 2 and n_periodic_dims <= 2:
                # True 2D system - compute area from cross product
                area = np.linalg.norm(np.cross(lattice_vectors[0], lattice_vectors[1]))
                if area > 1e-10:
                    config_section.area = area * ureg('angstrom**2')
            elif n_lattice_vectors == 1 and n_periodic_dims <= 1:
                # True 1D system - use length of single lattice vector
                length = np.linalg.norm(lattice_vectors[0])
                if length > 1e-10:
                    config_section.length = length * ureg('angstrom')
        except Exception as e:
            logger.debug(f'Could not compute geometric extents: {e}')

        # Set velocities if available
        if has_velocities:
            try:
                velocities = ase_atoms.get_velocities()
                if velocities is not None and len(velocities) == len(positions):
                    # get_velocities() returns ASE internal units
                    # (Å per Å·sqrt(amu/eV)); ase.units.fs converts to Å/fs
                    config_section.velocities = (
                        velocities * ase.units.fs * ureg('angstrom/fs')
                    )
            except Exception as e:
                logger.debug(f'Could not map velocities: {e}')

        return model_system
