# Outputs - Full Screen Diagram

!!! tip "Interactive Zoom & Pan"
    - **Scroll wheel** or **+/-** buttons to zoom
    - **Click and drag** to pan
    - **Keyboard shortcuts**: `+`/`-` to zoom, `0` to reset, `f` to fit
    - **↗** button to open in separate window
    - **⬇** button to download as SVG

This diagram shows the relationships between schema classes:

<div class="uml-diagram-card" markdown="1">

```mermaid
classDiagram
    class AbsorptionSpectrum {
    }
    class ElectronicBandGap {
    }
    class ElectronicEigenvalues {
    }
    class ElectronicSelfEnergy {
    }
    class Enthalpy {
    }
    class FermiSurface {
    }
    class HoppingMatrix {
    }
    class HybridizationFunction {
    }
    class MassDensity {
    }
    class Outputs {
    }
    class PhysicalProperty {
    }
    class QuasiparticleWeight {
    }
    class Temperature {
    }
    class TotalEnergy {
    }
    class TrajectoryOutputs {
    }
    Outputs <|-- TrajectoryOutputs
    Outputs *-- AbsorptionSpectrum : absorption_spectra
    Outputs *-- ElectronicBandGap
    Outputs *-- ElectronicEigenvalues
    Outputs *-- ElectronicSelfEnergy : electronic_self_energies
    Outputs *-- Enthalpy : enthalpies
    Outputs *-- FermiSurface
    Outputs *-- HoppingMatrix : hopping_matrices
    Outputs *-- HybridizationFunction
    Outputs *-- MassDensity : mass_densities
    Outputs *-- QuasiparticleWeight
    Outputs *-- Temperature
    Outputs *-- TotalEnergy : total_energies
```

</div>


---


_Diagram 2 of 3 (split due to large number of children)_

<div class="uml-diagram-card" markdown="1">

```mermaid
classDiagram
    class ElectronicBandStructure {
    }
    class ElectronicDensityOfStates {
    }
    class ElectronicGreensFunction {
    }
    class KineticEnergy {
    }
    class MolecularOrbitals {
    }
    class Outputs {
    }
    class PhysicalProperty {
    }
    class PotentialEnergy {
    }
    class Pressure {
    }
    class RadiusOfGyration {
    }
    class SCFSteps {
    }
    class TotalForce {
    }
    class TrajectoryOutputs {
    }
    class Volume {
    }
    class XASSpectrum {
    }
    Outputs <|-- TrajectoryOutputs
    Outputs *-- ElectronicBandStructure
    Outputs *-- ElectronicDensityOfStates : electronic_dos
    Outputs *-- ElectronicGreensFunction
    Outputs *-- KineticEnergy : kinetic_energies
    Outputs *-- MolecularOrbitals
    Outputs *-- PotentialEnergy : potential_energies
    Outputs *-- Pressure
    Outputs *-- RadiusOfGyration : radii_of_gyration
    Outputs *-- SCFSteps
    Outputs *-- TotalForce
    Outputs *-- Volume
    Outputs *-- XASSpectrum : xas_spectra
```

</div>


---


_Diagram 3 of 3 (split due to large number of children)_

<div class="uml-diagram-card" markdown="1">

```mermaid
classDiagram
    class ChemicalPotential {
    }
    class CrystalFieldSplitting {
    }
    class Occupancy {
    }
    class Outputs {
    }
    class Permittivity {
    }
    class PhysicalProperty {
    }
    class TrajectoryOutputs {
    }
    Outputs <|-- TrajectoryOutputs
    Outputs *-- ChemicalPotential
    Outputs *-- CrystalFieldSplitting
    Outputs *-- Occupancy : occupancies
    Outputs *-- Permittivity : permittivities
```

<p class="uml-legend__title">Legend</p>
<div class="uml-legend" role="list" aria-label="Diagram relationship legend">
<div class="uml-legend__item" role="listitem"><svg class="uml-legend__swatch" viewBox="0 0 64 16" aria-hidden="true"><line class="uml-legend__line" x1="54" y1="8" x2="22" y2="8"/><path class="uml-legend__head uml-legend__head--open" d="M10 8 L22 2 L22 14 Z"/></svg><span>inheritance (is-a)</span></div>
<div class="uml-legend__item" role="listitem"><svg class="uml-legend__swatch" viewBox="0 0 64 16" aria-hidden="true"><path class="uml-legend__head uml-legend__head--filled" d="M10 8 L16 2 L22 8 L16 14 Z"/><line class="uml-legend__line" x1="22" y1="8" x2="52" y2="8"/></svg><span>composition (has-a)</span></div>
</div>

</div>
