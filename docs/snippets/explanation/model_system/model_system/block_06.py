# After normalization, the derived cells sit on the representative configuration
for rep in configuration.representations:
    if rep.name == 'primitive':
        print(f'Primitive cell volume: {rep.volume}')
    elif rep.name == 'conventional':
        print(f'Conventional cell lattice: {rep.lattice_vectors}')

# Convert the configuration, with its own cell or a derived one, to ASE Atoms
atoms = configuration.to_ase_atoms()
conventional_atoms = configuration.to_ase_atoms(representation_index=1)
