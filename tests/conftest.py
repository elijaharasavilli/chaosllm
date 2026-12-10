import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLES = os.path.join(ROOT, "examples")


@pytest.fixture
def example():
    def path(name: str) -> str:
        exe = f'"{sys.executable}"'
        return f'{exe} "{os.path.join(EXAMPLES, name)}"'
    return path
