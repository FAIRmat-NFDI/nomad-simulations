import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / 'scripts'
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from gen_diagrams import partition_children_for_diagrams


def test_diagram_panels_have_canonical_order():
    children = {f'Child{index:02}' for index in range(7)}

    panels = partition_children_for_diagrams(
        {'Parent'}, children, {}, max_children_per_diagram=4
    )

    assert panels == [
        {'Parent', 'Child00', 'Child01', 'Child02', 'Child03'},
        {'Parent', 'Child04', 'Child05', 'Child06'},
    ]


def test_diagram_panels_keep_connected_children_together():
    panels = partition_children_for_diagrams(
        {'Parent'},
        {'A', 'B', 'C', 'D', 'E'},
        {'inherit': [('B', 'E', '')]},
        max_children_per_diagram=3,
    )

    assert panels == [{'Parent', 'A', 'B', 'E'}, {'Parent', 'C', 'D'}]
