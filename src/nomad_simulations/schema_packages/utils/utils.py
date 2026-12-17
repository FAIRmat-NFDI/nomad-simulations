from __future__ import annotations

import functools
import inspect
from collections import Counter
from math import factorial
from typing import TYPE_CHECKING, Any, TypeVar

from nomad.datamodel.data import ArchiveSection
from nomad.utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from structlog.stdlib import BoundLogger

DEFAULT_LOGGER = get_logger(__name__)


def log(
    function: Callable | None = None,
    logger: BoundLogger = DEFAULT_LOGGER,
    exc_msg: str | None = None,
    exc_raise: bool = False,
    default: Any = None,
):
    """
    Function decorator to log exceptions.

    Args:
        function (Callable): function to evaluate
        logger (Logger, optional): logger to attach exceptions
        exc_msg (str, optional): prefix to exception
        exc_raise (bool, optional): if True will raise error
        default (Any, optional): return value of function if error
    """

    def _log(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            _logger = kwargs.get('logger', logger)
            _exc_msg = kwargs.get(
                'exc_msg', exc_msg or f'Exception raised in {func.__name__}:'
            )
            _exc_raise = kwargs.get('exc_raise', exc_raise)
            # PEP 649/749: runtime annotations belong on the decorated wrapper.
            wrapper.__annotations__['logger'] = _logger
            try:
                return func(
                    *args,
                    **{
                        key: val
                        for key, val in kwargs.items()
                        if key in inspect.signature(func).parameters
                    },
                )
            except Exception as e:
                _logger.warning(f'{_exc_msg} {e}')
                if _exc_raise:
                    raise e
                return kwargs.get('default', default)

        return wrapper

    return _log(function) if function is not None else _log


def get_related_section(
    section: ArchiveSection,
    path: str,
    logger: BoundLogger,
    index: int = 0,
    warn_if_missing: bool = False,
) -> ArchiveSection | None:
    """
    Gets a section related to `section` by following `path`, an `m_xpath` expression
    relative to `section` (e.g., `'m_parent.electronic_eigenvalues'` for a sibling, or
    `'m_parent.model_system_ref'` for a reference held by the parent). The path names
    where the related section sits in the layout, so a change of layout changes only
    the path at the call site.

    If the path resolves to a list, the element `index` of that list is returned.
    Results, including `None`, are cached in `section.m_cache` per path and index.

    Args:
        section (ArchiveSection): The section the path starts from.
        path (str): The `m_xpath` expression relative to `section`.
        logger (BoundLogger): The logger to log messages.
        index (int): The element to return if the path resolves to a list.
        warn_if_missing (bool): If True, log an out-of-range `index` as a warning. If
            False (default), log it as a debug message, for related sections that may
            legitimately be absent.

    Returns:
        ArchiveSection | None: The related section. `None` if `path` is empty (logged
        as a warning), if `index` is out of range (logged as a warning or a debug
        message, see `warn_if_missing`), or if nothing is found at `path` (not logged).
    """
    if not path:
        logger.warning('The path to the related section is empty.')
        return None

    cache_key = f'_related_{path}_{index}'
    if cache_key in section.m_cache:
        return section.m_cache[cache_key]

    related = section.m_xpath(path, dict=False)
    result = related
    if isinstance(related, list):
        result = None
        if index < len(related):
            result = related[index]
        else:
            log_method = logger.warning if warn_if_missing else logger.debug
            log_method(
                'The index %s of the related section "%s" is out of range '
                '(length: %s).',
                index,
                path,
                len(related),
            )

    section.m_cache[cache_key] = result
    return result


def get_sibling_section(
    section: ArchiveSection,
    sibling_section_name: str,
    logger: BoundLogger,
    index_sibling: int = 0,
    warn_if_missing: bool = False,
) -> ArchiveSection | None:
    """
    Gets the sibling section `sibling_section_name` of `section`, i.e., the related
    section at the path `'m_parent.<sibling_section_name>'`. See `get_related_section`.

    Args:
        section (ArchiveSection): The section whose sibling is retrieved.
        sibling_section_name (str): The name of the sibling in the parent of `section`.
        logger (BoundLogger): The logger to log messages.
        index_sibling (int): The element to return if the sibling is a list.
        warn_if_missing (bool): See `get_related_section`.

    Returns:
        ArchiveSection | None: The sibling section, or `None` as in
        `get_related_section`; an empty `sibling_section_name` is logged as a warning.
    """
    if not sibling_section_name:
        logger.warning('The sibling_section_name is empty.')
        return None
    return get_related_section(
        section,
        f'm_parent.{sibling_section_name}',
        logger,
        index=index_sibling,
        warn_if_missing=warn_if_missing,
    )


# ? Check if this utils deserves its own file after extending it
class RussellSaundersState:
    @classmethod
    def generate_Js(cls, J1: float, J2: float, rising=True):
        J_min, J_max = sorted([abs(J1), abs(J2)])
        generator = range(
            int(J_max - J_min) + 1
        )  # works for both for fermions and bosons
        if rising:
            for jj in generator:
                yield J_min + jj
        else:
            for jj in generator:
                yield J_max - jj

    @classmethod
    def generate_MJs(cls, J, rising=True):
        generator = range(int(2 * J + 1))
        if rising:
            for m in generator:
                yield -J + m
        else:
            for m in generator:
                yield J - m

    def __init__(self, *args, **kwargs):
        self.J = kwargs.get('J')
        if self.J is None:
            raise TypeError
        self.occupation = kwargs.get('occ')
        if self.occupation is None:
            raise TypeError

    @property
    def multiplicity(self):
        return 2 * self.J + 1

    @property
    def degeneracy(self):
        return factorial(int(self.multiplicity)) / (
            factorial(int(self.multiplicity - self.occupation))
            * factorial(self.occupation)
        )


# TODO remove function in nomad.atomutils
def get_composition(children_names: list[str]) -> str | None:
    """
    Build a canonical composition string like ``X(m)Y(n)`` from child names.

    Notes
    -----
    - Names are **counted case-sensitively** (``"A"`` and ``"a"`` are distinct).
    - Output terms are ordered by a **case-insensitive** primary sort
      (using ``str.casefold()``), with a **deterministic tie-breaker** on the
      original string (i.e., sorted by ``(name.casefold(), name)``).
      This makes the result independent of the input order while preserving
      distinct case variants as separate terms.
    - All items are converted to strings via ``str(...)`` before counting.
    - Returns ``None`` if the input list is empty.

    Parameters
    ----------
    children_names : list[str]
        Child names to count.

    Returns
    -------
    str | None
        Canonical composition string, or ``None`` if no names were provided.

    Examples
    --------
    >>> get_composition(['H', 'O', 'H'])
    'H(2)O(1)'
    >>> get_composition(['a', 'A', 'b'])
    'A(1)a(1)b(1)'
    """
    if not children_names:
        return None

    counts = Counter(children_names)
    parts = [
        f'{name}({counts[name]})'
        for name in sorted(counts, key=lambda s: (s.casefold(), s))
    ]
    return ''.join(parts) if parts else None


FoldResult = TypeVar('FoldResult')


def fold_tree(
    combine: Callable[[Any, list[FoldResult]], FoldResult], node: Any
) -> FoldResult:
    """
    Fold a tree of system definitions bottom-up along their subsystems.

    The children are folded first; `combine` then receives the node and the list of
    their results, in the order of `get_sub_systems()`, and returns the result for the
    node.
    A rule that needs a value from the parent (e.g., the depth) returns a function
    that takes that value; the caller applies the root's function.

    Args:
        combine (Callable): The rule for one node, given the node and its children's results.
        node (Any): The root of the tree. Cycles are not detected here.

    Returns:
        FoldResult: The result of `combine` for the root.
    """
    return combine(
        node, [fold_tree(combine, child) for child in node.get_sub_systems()]
    )


def run_together(*rules: Callable[[Any, list], Any]) -> Callable[[Any, list], tuple]:
    """
    Combine several `fold_tree` rules into one, so that a single traversal runs all of
    them.

    Each rule keeps its own result: for every node, rule `i` receives only the `i`-th
    entry of each child's result tuple.

    Args:
        *rules (Callable): The rules to run, each with the signature `combine` has in
            `fold_tree`.

    Returns:
        Callable: A rule whose result is the tuple of the results of `rules`.
    """

    def combined(node: Any, children: list[tuple]) -> tuple:
        return tuple(
            rule(node, [child[i] for child in children]) for i, rule in enumerate(rules)
        )

    return combined


def catch_not_implemented(func: Callable) -> Callable:
    """
    Decorator to default comparison functions outside the same class to `False`.
    """

    def wrapper(self, other) -> bool:
        if not isinstance(other, self.__class__):
            return False  # ? should this throw an error instead?
        try:
            return func(self, other)
        except (TypeError, NotImplementedError):
            return False

    return wrapper
