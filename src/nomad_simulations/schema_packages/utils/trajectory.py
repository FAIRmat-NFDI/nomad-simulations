"""Ordering of saved configurations without changing archive storage paths."""

from math import isfinite


def configuration_time_seconds(section) -> float | None:
    """Return a finite physical coordinate, independently of any references."""
    time = getattr(section, 'time', None)
    if time is None:
        return None
    try:
        value = float(time.to('second').magnitude)
    except (AttributeError, TypeError, ValueError):
        return None
    return value if isfinite(value) else None


def validate_configuration_coordinates(section, logger) -> None:
    """Diagnose unusable time without inferring coordinates or matching links.

    Missing coordinates and repeated source steps are valid. A reference may
    reuse a structure, so its target need not carry equal step/time values.
    """
    if (
        getattr(section, 'time', None) is not None
        and configuration_time_seconds(section) is None
    ):
        logger.warning(
            'Invalid physical configuration time; time ordering is unavailable.'
        )


def ordered_configurations(sections, step_attribute='step') -> list:
    """Use complete unique source steps, then physical times, then source order.

    Repeated source steps indicate an ambiguous/restarted progression: retain
    its source order rather than sorting segments together by another clock.
    Execution wall times are deliberately not a trajectory coordinate.
    """
    sections = list(sections)
    steps = [getattr(section, step_attribute, None) for section in sections]
    known_steps = [step for step in steps if step is not None]
    if len(set(known_steps)) != len(known_steps):
        return sections
    if sections and len(known_steps) == len(sections):
        return sorted(sections, key=lambda section: getattr(section, step_attribute))

    times = []
    for section in sections:
        value = configuration_time_seconds(section)
        if value is None:
            return sections
        times.append(value)
    if len(set(times)) == len(times):
        return [
            section for _, section in sorted(zip(times, sections), key=lambda x: x[0])
        ]
    return sections


def configuration_label(section, index, step_attribute='step') -> str:
    """Name a generated task using a source coordinate or a display ordinal.

    The fallback ordinal identifies a generated task, not a source iteration.
    """
    step = getattr(section, step_attribute, None)
    if step is not None:
        return f'Step {step}'
    time = getattr(section, 'time', None)
    if configuration_time_seconds(section) is not None:
        return f'Time {time.to("ps").magnitude:g} ps'
    return f'Task {index}'
