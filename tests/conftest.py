import os

import pytest

FAKE_CLI_FIXTURES = {"router", "toy"}   # these start stand-in agent CLIs written as shebang scripts


def pytest_collection_modifyitems(config, items):
    if os.name != "nt":
        return
    skip = pytest.mark.skip(reason="stand-in agent CLIs are shebang scripts; run this test under WSL/Linux")
    for item in items:
        if FAKE_CLI_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(skip)
