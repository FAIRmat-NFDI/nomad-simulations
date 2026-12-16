import pytest
from nomad.datamodel import EntryArchive

from nomad_simulations.schema_packages.model_method import ModelMethod
from nomad_simulations.schema_packages.model_system import Configuration, ModelSystem
from nomad_simulations.schema_packages.outputs import (
    Outputs,
    TrajectoryOutputs,
)
from nomad_simulations.schema_packages.properties import (
    ElectronicBandGap,
    Enthalpy,
    MassDensity,
    Pressure,
    Volume,
)

from . import logger
from .conftest import generate_simulation  # generate_scf_electronic_band_gap_template


class TestOutputs:
    """
    Test the `Outputs` class defined in `outputs.py`.
    """

    def test_thermodynamic_properties_round_trip(self):
        simulation = generate_simulation(
            outputs=[
                TrajectoryOutputs(
                    step=5,
                    pressures=[Pressure(value=101325)],
                    volumes=[Volume(value=1e-27)],
                    mass_densities=[MassDensity(value=1000)],
                    enthalpies=[Enthalpy(value=2e-20)],
                )
            ]
        )
        restored = EntryArchive.m_from_dict(EntryArchive(data=simulation).m_to_dict())
        output = restored.data.outputs[0]

        assert output.pressures[0].value.to('pascal').magnitude == 101325
        assert output.volumes[0].value.to('meter**3').magnitude == 1e-27
        assert output.mass_densities[0].value.to('kg/meter**3').magnitude == 1000
        assert output.enthalpies[0].value.to('joule').magnitude == 2e-20

    @pytest.mark.parametrize(
        'band_gaps, values, result_length, result',
        [
            # no properties to extract
            ([], [], 0, []),
            # non-spin polarized case
            ([ElectronicBandGap()], [2.0], 0, []),
            # spin polarized case
            (
                [
                    ElectronicBandGap(spin_channel=0),
                    ElectronicBandGap(spin_channel=1),
                ],
                [1.0, 1.5],
                2,
                [
                    ElectronicBandGap(spin_channel=0),
                    ElectronicBandGap(spin_channel=1),
                ],
            ),
        ],
    )
    def test_extract_spin_polarized_properties(
        self,
        band_gaps: list[ElectronicBandGap],
        values: list[float],
        result_length: int,
        result: list[ElectronicBandGap],
    ):
        """
        Test the `extract_spin_polarized_property` method.

        Args:
            band_gaps (list[ElectronicBandGap]): The `ElectronicBandGap` sections to be stored under `Outputs`.
            values (list[float]): The values to be assigned to the `ElectronicBandGap` sections.
            result_length (int): The expected length extracted from `extract_spin_polarized_property`.
            result (list[ElectronicBandGap]): The expected result of the `extract_spin_polarized_property` method.
        """
        outputs = Outputs()

        for i, band_gap in enumerate(band_gaps):
            band_gap.value = values[i]
            outputs.electronic_band_gaps.append(band_gap)
        gaps = outputs.extract_spin_polarized_property(
            property_name='electronic_band_gaps'
        )
        assert len(gaps) == result_length
        if len(result) > 0:
            for i, result_gap in enumerate(result):
                result_gap.value = values[i]
                # ? comparing the sections does not work
                assert gaps[i].value == result_gap.value
        else:
            assert gaps == result

    @pytest.mark.parametrize(
        'model_method',
        [(None), (ModelMethod(name='example'))],
    )
    def test_set_model_method_ref(self, model_method: ModelMethod | None):
        """
        Test the `set_model_method_ref` method.

        Args:
            model_method (Optional[ModelMethod]): The `ModelMethod` to be tested for the `model_method_ref` reference
            stored in `Outputs`.
        """
        outputs = Outputs()
        simulation = generate_simulation(
            model_method=[model_method] if model_method else [], outputs=[outputs]
        )
        model_method_ref = outputs.set_model_method_ref()
        if model_method is not None:
            assert model_method_ref == simulation.model_method[-1]
            assert model_method_ref.name == 'example'
        else:
            assert model_method_ref is None

    @pytest.mark.parametrize(
        'model_system, model_method',
        [
            pytest.param(None, None, id='no-system-no-method'),
            pytest.param(
                ModelSystem(configurations=[Configuration()]),
                None,
                id='system-only',
            ),
            pytest.param(None, ModelMethod(name='example method'), id='method-only'),
            pytest.param(
                ModelSystem(configurations=[Configuration()]),
                ModelMethod(name='example method'),
                id='system-and-method',
            ),
        ],
    )
    def test_normalize(
        self, model_system: ModelSystem | None, model_method: ModelMethod | None
    ):
        """
        Test the `normalize` method.

        Args:
            model_system (Optional[ModelSystem]): The `ModelSystem` stored under `Simulation.model_system`.
            `model_system_ref` is stated by the parser only, so it stays unset after normalization.
            model_method (Optional[ModelMethod]): The expected `model_method_ref` obtained after normalization and
            initially stored under `Simulation.model_method[0]`.
        """
        outputs = Outputs()
        simulation = generate_simulation(
            model_system=model_system,
            model_method=[model_method] if model_method else [],
            outputs=[outputs],
        )
        outputs.normalize(archive=EntryArchive(), logger=logger)
        assert outputs.model_system_ref is None
        if model_method is not None:
            assert outputs.model_method_ref == simulation.model_method[-1]
            assert outputs.model_method_ref.name == 'example method'
        else:
            assert outputs.model_method_ref is None
