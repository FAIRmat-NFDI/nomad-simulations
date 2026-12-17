# After normalization, for a bulk system definition with a representative configuration
symmetry = definition.representative_symmetry
if symmetry is not None:
    space_group = symmetry.space_group_number
    point_group = symmetry.point_group_symbol
