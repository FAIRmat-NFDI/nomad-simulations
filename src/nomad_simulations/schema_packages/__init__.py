from typing import Any, cast

from nomad.config.models.plugins import SchemaPackageEntryPoint
from nomad.units import ureg
from pydantic import Field


class NOMADSimulationsEntryPoint(SchemaPackageEntryPoint):
    dos_energy_tolerance: Any = Field(
        8.01088e-21 * ureg.joule,
        description='Tolerance of the DOS energies to match the reference of energies in the DOS normalize function.',
    )
    dos_intensities_threshold: float = Field(
        1e-8,
        description='Threshold value (in joules^-1) at which the DOS intensities are considered non-zero.',
    )
    occupation_tolerance: float = Field(
        1e-3,
        description='Tolerance for the occupation of a eigenstate to be non-occupied.',
    )
    mo_occupation_cutoff: float = Field(
        1e-6,
        ge=0.0,
        description='`MolecularOrbitals` frontier resolution: an orbital with occupation '
        'above this counts as occupied when resolving HOMO/LUMO.',
    )
    mo_occupation_slack: float = Field(
        0.1,
        ge=0.0,
        description='`MolecularOrbitals` occupations: slack on the [0, 2] bound. '
        'Occupation numbers from approximate methods (e.g. MP2/CC natural orbitals) can '
        'fall slightly outside [0, 2]; entries beyond [0 - slack, 2 + slack] are flagged '
        'and clamped into [0, 2].',
    )
    fermi_surface_tolerance: float = Field(
        1e-8,
        description='Tolerance (in joules) for energies to be close to the Fermi level and hence define the Fermi surface of a material.',
    )
    symmetry_tolerance: float = Field(
        0.01,
        description='Symmetry precision (spglib `symprec`, in angstrom) shared by the MatID symmetry '
        'analysis of `ModelSystem` and by the SeeKpath high-symmetry k-point resolution, so both '
        'derive the symmetry with the same tolerance.',
    )
    cluster_threshold: float = Field(
        2.5,
        description='Threshold for the distance between atoms to be considered in the same cluster.',
    )
    limit_system_type_classification: float = Field(
        64,
        description='Limite of the number of atoms in the unit cell to be treated for the system type classification from MatID to work. This is done to avoid overhead of the package.',
    )
    equal_cell_positions_tolerance: float = Field(
        12,
        description='Decimal order or tolerance (in meters) for comparing cell positions.',
    )

    def load(self):
        # Eager import so the GUI metainfo includes the `basis_set` package (#331)
        import nomad_simulations.schema_packages.basis_set  # noqa: F401
        from nomad_simulations.schema_packages.general import m_package

        return m_package


# Mypy treats the positional defaults in Pydantic's Field() as required arguments.
nomad_simulations_plugin = NOMADSimulationsEntryPoint(  # type: ignore[call-arg]
    name='NOMADSimulations',
    description='A NOMAD plugin for FAIR schemas for simulation data.',
)


def _get_plugin_configuration() -> NOMADSimulationsEntryPoint:
    """Return the registered simulations entry point with its configured overrides."""
    from nomad.config import config

    return cast(
        NOMADSimulationsEntryPoint,
        config.get_plugin_entry_point(
            'nomad_simulations.schema_packages:nomad_simulations_plugin'
        ),
    )
