import numpy as np
from nomad.units import ureg

from nomad_simulations.schema_packages.model_system import (
    AlternativeRepresentation,
    Configuration,
)


def alternative_representation_example() -> Configuration:
    """Attach a primitive representation to a Configuration."""
    configuration = Configuration()
    configuration.lattice_vectors = np.eye(3) * 5.43 * ureg.angstrom
    configuration.positions = (
        np.array([[0.0, 0.0, 0.0], [1.3575, 1.3575, 1.3575]]) * ureg.angstrom
    )

    configuration.representations.append(
        AlternativeRepresentation(
            name='primitive',
            crystal_cell_type='primitive',
            lattice_vectors=np.eye(3) * 2.715 * ureg.angstrom,
        )
    )

    return configuration
