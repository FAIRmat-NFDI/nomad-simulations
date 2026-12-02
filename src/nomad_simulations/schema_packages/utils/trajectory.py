"""Ordering of saved configurations without changing archive storage paths."""

from math import isfinite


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
        time = getattr(section, 'time', None)
        if time is None:
            return sections
        value = float(time.to('second').magnitude)
        if not isfinite(value):
            return sections
        times.append(value)
    if len(set(times)) == len(times):
        return [
            section for _, section in sorted(zip(times, sections), key=lambda x: x[0])
        ]
    return sections


def configuration_label(section, index, step_attribute='step') -> str:
    """Label source coordinates without manufacturing a missing step number."""
    step = getattr(section, step_attribute, None)
    if step is not None:
        return f'Step {step}'
    time = getattr(section, 'time', None)
    if time is not None:
        return f'Time {time.to("ps").magnitude:g} ps'
    return f'Saved configuration {index}'
