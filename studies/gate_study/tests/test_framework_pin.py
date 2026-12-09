"""G-7: the framework behaviours the study relies on (SPEC 9.2)."""
import pytest

from gatestudy import checks


@pytest.mark.parametrize("name", list(checks.PINS))
def test_pin(name):
    passed, detail = checks.PINS[name]()
    assert passed, detail
