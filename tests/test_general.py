import numpy as np
import pytest
from nomad.datamodel import EntryArchive

from nomad_simulations.schema_packages.general import Simulation
from nomad_simulations.schema_packages.model_system import (
    ModelSystem,
    SubSystemEdge,
    SystemDefinition,
)
from nomad_simulations.schema_packages.particle_state import AtomState

from . import logger


def _edges(children):
    """Wrap child system definitions in subsystem edges."""
    return [SubSystemEdge(nested_system=child) for child in children]


class TestSimulation:
    """
    Test the `Simulation` class defined in general.py
    """

    @pytest.mark.parametrize(
        'system, result',
        [
            pytest.param(SystemDefinition(name='depth 0'), [0], id='root-only'),
            pytest.param(
                SystemDefinition(
                    name='depth 0',
                    sub_systems=_edges(
                        [
                            SystemDefinition(name='depth 1'),
                            SystemDefinition(name='depth 1'),
                        ]
                    ),
                ),
                [0, 1, 1],
                id='two-children',
            ),
            pytest.param(
                SystemDefinition(
                    name='depth 0',
                    sub_systems=_edges(
                        [
                            SystemDefinition(
                                name='depth 1',
                                sub_systems=_edges([SystemDefinition(name='depth 2')]),
                            ),
                            SystemDefinition(name='depth 1'),
                        ]
                    ),
                ),
                [0, 1, 2, 1],
                id='grandchild',
            ),
        ],
    )
    def test_set_system_branch_depth(self, system: SystemDefinition, result: list[int]):
        """
        Test the `_set_system_branch_depth` method.

        Args:
            system (SystemDefinition): The root of the system hierarchy to set the branch depths for.
            result (list[int]): The expected branch depths for each system in the hierarchy.
        """
        simulation = Simulation(model_system=ModelSystem(system_definitions=[system]))
        for system_parent in simulation.model_system.system_definitions:
            system_parent.branch_depth = 0
            if len(system_parent.get_sub_systems()) == 0:
                continue
            simulation._set_system_branch_depth(system_parent=system_parent)

        # TODO move this into its own method to handle `SystemDefinition` hierarchies (see below `get_system_recurs`)
        def get_flat_depths(
            system_parent: SystemDefinition, quantity_name: str, value=None
        ):
            if value is None:
                value = []
            for system_child in system_parent.get_sub_systems():
                val = getattr(system_child, quantity_name)
                value.append(val)
                get_flat_depths(
                    system_parent=system_child, quantity_name=quantity_name, value=value
                )
            return value

        value = get_flat_depths(
            system_parent=simulation.model_system.system_definitions[0],
            quantity_name='branch_depth',
            value=[0],
        )
        assert value == result

    @pytest.mark.parametrize(
        'has_atom_indices, mol_label_list, n_mol_list, atom_labels_list, composition_formula_list, custom_formulas',
        [
            pytest.param(
                True,
                ['H20'],
                [3],
                [['H', 'O', 'O']],
                ['group_H20(1)', 'H20(3)', 'H(1)O(2)', 'H(1)O(2)', 'H(1)O(2)'],
                [None, None, None, None, None],
                id='pure-system',
            ),
            pytest.param(
                True,
                [None],
                [3],
                [['H', 'O', 'O']],
                ['H(3)O(6)', 'H(3)O(6)', 'H(1)O(2)', 'H(1)O(2)', 'H(1)O(2)'],
                [None, None, None, None, None],
                id='missing-branch-labels',
            ),
            pytest.param(
                True,
                ['H20'],
                [3],
                [[None, None, None]],
                ['group_H20(1)', 'H20(3)', None, None, None],
                [None, None, None, None, None],
                id='missing-atom-labels',
            ),
            pytest.param(
                False,
                ['H20'],
                [3],
                [['H', 'O', 'O']],
                ['group_H20(1)', 'H20(3)', None, None, None],
                [None, None, None, None, None],
                id='missing-atom-indices',
            ),
            pytest.param(
                True,
                ['H20'],
                [3],
                [['H', 'O', 'O']],
                ['waters(1)', 'water_molecules(3)', 'H(1)O(2)', 'H(1)O(2)', 'H(1)O(2)'],
                ['waters(1)', 'water_molecules(3)', None, None, None],
                id='custom-formulas',
            ),
            pytest.param(
                True,
                ['H20', 'Methane'],
                [5, 2],
                [['H', 'O', 'O'], ['C', 'H', 'H', 'H', 'H']],
                [
                    'group_H20(1)group_Methane(1)',
                    'H20(5)',
                    'H(1)O(2)',
                    'H(1)O(2)',
                    'H(1)O(2)',
                    'H(1)O(2)',
                    'H(1)O(2)',
                    'Methane(2)',
                    'C(1)H(4)',
                    'C(1)H(4)',
                ],
                [None, None, None, None, None, None, None, None, None, None],
                id='binary-mixture',
            ),
        ],
    )
    def test_system_hierarchy_for_molecules(
        self,
        has_atom_indices: bool,
        mol_label_list: list[str],
        n_mol_list: list[int],
        atom_labels_list: list[str],
        composition_formula_list: list[str],
        custom_formulas: list[str],
    ):
        """
        Test the `Simulation` normalization for obtaining `Model.System.composition_formula` for atoms and molecules.

        Args:
            has_atom_indices (bool): Specifies if the atom_indices should be populated during parsing.
            Without atom_indices, the composition formulas for the deepest level of the hierarchy
            should not be populated.
            mol_label_list (list[str]): Molecule types for generating the hierarchy.
            n_mol_list (list[int]): Number of molecules for each molecule type. Should be same
            length as mol_label_list.
            atom_labels_list (list[str]): Atom labels for each molecule type. Should be same length as
            mol_label_list, with each entry being a list of corresponding atom labels.
            composition_formula_list (list[str]): Resulting composition formulas after normalization. The
            ordering is dictated by the recursive traversing of the hierarchy in get_system_recurs(),
            which follows each branch to its deepest level before moving to the next branch, i.e.,
        """

        ### Generate the system hierarchy
        model_system = SystemDefinition()
        simulation = Simulation(
            model_system=ModelSystem(system_definitions=[model_system])
        )
        model_system.branch_label = 'Total System'
        model_system.composition_formula = custom_formulas[0]
        ctr_comp = 1
        if has_atom_indices:
            model_system.particle_indices = np.empty(0, dtype=np.int32)

        # add the atoms to the root SystemDefinition's particle_states.
        for mol_label, n_mol, atom_labels in zip(
            mol_label_list, n_mol_list, atom_labels_list
        ):
            # Create a branch (group) for this molecule type.
            model_system_mol_group = SystemDefinition()
            if has_atom_indices:
                model_system_mol_group.particle_indices = np.empty(0, dtype=np.int32)
            model_system_mol_group.branch_label = (
                f'group_{mol_label}' if mol_label is not None else None
            )
            model_system_mol_group.composition_formula = custom_formulas[ctr_comp]
            ctr_comp += 1
            model_system.add_sub_system(model_system_mol_group)
            for _ in range(n_mol):
                # Create a branch for an individual molecule.
                model_system_mol = SystemDefinition(branch_label=mol_label)
                model_system_mol.branch_label = mol_label
                model_system_mol.composition_formula = custom_formulas[ctr_comp]
                ctr_comp += 1
                model_system_mol_group.add_sub_system(model_system_mol)
                # Add the corresponding atoms to the global atom list (particle_states)
                for atom_label in atom_labels:
                    if atom_label is not None:
                        # Instantiate directly with the chemical symbol
                        model_system.particle_states.append(
                            AtomState(chemical_symbol=atom_label)
                        )
                n_atoms = len(model_system.particle_states)
                particle_indices = np.arange(n_atoms - len(atom_labels), n_atoms)
                if has_atom_indices:
                    model_system_mol.particle_indices = particle_indices
                    if model_system_mol_group.particle_indices is None:
                        model_system_mol_group.particle_indices = particle_indices
                    else:
                        model_system_mol_group.particle_indices = np.append(
                            model_system_mol_group.particle_indices, particle_indices
                        )
                    if model_system.particle_indices is None:
                        model_system.particle_indices = particle_indices
                    else:
                        model_system.particle_indices = np.append(
                            model_system.particle_indices, particle_indices
                        )

        simulation.normalize(EntryArchive(), logger)

        ### Traverse the hierarchy recursively and check the results
        assert model_system.composition_formula == composition_formula_list[0]
        ctr_comp = 1

        # TODO move this into its own method to handle `SystemDefinition` hierarchies (see above `get_flat_depths`)
        def get_system_recurs(systems: list[SystemDefinition], ctr_comp: int) -> int:
            for sys in systems:
                assert sys.composition_formula == composition_formula_list[ctr_comp]
                ctr_comp += 1
                subsystems = sys.get_sub_systems()
                if subsystems:
                    ctr_comp = get_system_recurs(subsystems, ctr_comp)
            return ctr_comp

        _ = get_system_recurs(systems=model_system.get_sub_systems(), ctr_comp=ctr_comp)

    @pytest.mark.parametrize(
        'particle_identities, expected_formula',
        [
            pytest.param([('H', 1), ('H', 1), ('O', 8)], 'H(2)O(1)', id='water'),
            pytest.param([('Fe', 26), ('O', 8)], 'Fe(1)O(1)', id='iron-oxide'),
            pytest.param(
                [('Fe', 26), ('O', 8), ('X', 0)], 'Fe(1)O(1)X(1)', id='with-ghost-atom'
            ),
            pytest.param([('X', 0)], 'X(1)', id='ghost-atom-only'),
            pytest.param(
                [('Fe', 26), ('O', 8), (None, 150)], None, id='with-unresolved-atom'
            ),
        ],
    )
    def test_root_leaf_composition_from_symbols_no_subsystems(
        self,
        particle_identities: list[tuple[str | None, int]],
        expected_formula: str | None,
    ):
        """
        Root with no subsystems/particle_indices derives composition from its own symbols.
        """
        root = SystemDefinition()
        root.particle_states.extend(
            AtomState(chemical_symbol=symbol, atomic_number=number)
            for symbol, number in particle_identities
        )

        sim = Simulation(model_system=ModelSystem(system_definitions=[root]))
        sim.normalize(EntryArchive(), logger=logger)

        assert root.particle_indices is None  # root doesn't store indices
        assert root.composition_formula == expected_formula

    def test_root_leaf_custom_composition_preserved(self):
        """
        Pre-set custom composition on root is not overwritten during normalize.
        """
        root = SystemDefinition(composition_formula='Custom(1)')
        for sym in ['H', 'H', 'O']:
            root.particle_states.append(AtomState(chemical_symbol=sym))

        sim = Simulation(model_system=ModelSystem(system_definitions=[root]))
        sim.normalize(EntryArchive(), logger=logger)

        assert root.composition_formula == 'Custom(1)'

    @pytest.mark.parametrize(
        'children, expected',
        [
            pytest.param(
                [
                    SystemDefinition(name='group_PEO_0', branch_label='molecule_group'),
                    SystemDefinition(name='group_SOL', branch_label='molecule_group'),
                ],
                'group_PEO_0(1)group_SOL(1)',
                id='distinct-names',
            ),
            pytest.param(
                [
                    SystemDefinition(name='PEO_0', branch_label='molecule'),
                    SystemDefinition(name='PEO_0', branch_label='molecule'),
                ],
                'PEO_0(2)',
                id='repeated-name',
            ),
            pytest.param(
                [
                    SystemDefinition(name='named'),
                    SystemDefinition(branch_label='fallback'),
                ],
                'fallback(1)named(1)',
                id='branch-label-fallback',
            ),
        ],
    )
    def test_composition_counts_child_names_before_branch_roles(
        self, children, expected
    ):
        system = SystemDefinition(sub_systems=_edges(children))

        assert Simulation.get_composition_formula(system) == expected

    def test_polymer_composition_retains_explicit_group_layers(self):
        molecules = []
        for _ in range(2):
            molecules.append(
                SystemDefinition(
                    name='PEO_0',
                    branch_label='molecule',
                    sub_systems=_edges(
                        [
                            SystemDefinition(
                                name='group_CH3',
                                branch_label='monomer_group',
                                sub_systems=_edges(
                                    [
                                        SystemDefinition(
                                            name='CH3', branch_label='monomer'
                                        )
                                        for _ in range(2)
                                    ]
                                ),
                            ),
                            SystemDefinition(
                                name='group_PEO_1',
                                branch_label='monomer_group',
                                sub_systems=_edges(
                                    [
                                        SystemDefinition(
                                            name='PEO_1', branch_label='monomer'
                                        )
                                        for _ in range(3)
                                    ]
                                ),
                            ),
                        ]
                    ),
                )
            )
        group = SystemDefinition(
            name='group_PEO_0',
            branch_label='molecule_group',
            sub_systems=_edges(molecules),
        )
        root = SystemDefinition(sub_systems=_edges([group]))

        Simulation.set_composition_formula(root)

        assert root.composition_formula == 'group_PEO_0(1)'
        assert group.composition_formula == 'PEO_0(2)'
        for molecule in molecules:
            assert molecule.composition_formula == 'group_CH3(1)group_PEO_1(1)'
            assert molecule.get_sub_systems()[0].composition_formula == 'CH3(2)'
            assert molecule.get_sub_systems()[1].composition_formula == 'PEO_1(3)'
        restored = SystemDefinition.m_from_dict(root.m_to_dict())
        Simulation.set_composition_formula(restored)
        assert restored.m_to_dict() == root.m_to_dict()

    def test_custom_internal_composition_is_not_rewritten(self):
        root = SystemDefinition(
            composition_formula='Custom(1)',
            sub_systems=_edges(
                [SystemDefinition(name='group_PEO_0', branch_label='molecule_group')]
            ),
        )

        Simulation.set_composition_formula(root)

        assert root.composition_formula == 'Custom(1)'
