"""Tester for læring av merkeeffekt."""

from datetime import UTC, datetime, timedelta

from custom_components.effektstyring.learn import PowerLearner

T0 = datetime(2026, 12, 2, 9, tzinfo=UTC)


def test_learns_and_rejects_single_spike():
    learner = PowerLearner()
    value = learner.update(None, 900, T0)
    assert value == 900
    value = learner.update(value, 1000, T0)  # litt høyere: med en gang
    assert value == 1000
    value = learner.update(value, 9000, T0 + timedelta(seconds=5))  # topp
    assert value == 1000
    value = learner.update(value, 1000, T0 + timedelta(seconds=10))
    value = learner.update(value, 9000, T0 + timedelta(seconds=80))
    assert value == 1000  # topp nr. 2 starter på nytt


def test_too_low_first_value_is_corrected_when_steady():
    """Bereder lært til 488 W, men trekker 1810 W: rettes etter et minutt."""
    learner = PowerLearner()
    value = 488
    for s in range(0, 70, 5):
        value = learner.update(value, 1810 + (s % 10), T0 + timedelta(seconds=s))
    assert value >= 1810
