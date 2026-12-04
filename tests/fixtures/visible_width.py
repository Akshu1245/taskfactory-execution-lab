"""PIPELINE TEST FIXTURE ONLY. Hand-written to exercise export + Harbor plumbing.
Never shipped as a sample task (the guide requires model-generated tasks from the pipeline)."""
REF_SRC = '''

def visible_width(text: str) -> int:
    """Return the number of terminal columns ``text`` occupies, ignoring ANSI styles."""
    from ._compat import strip_ansi

    return len(strip_ansi(text))
'''
TESTS = '''import click
from click.utils import visible_width


def test_plain():
    assert visible_width("abc") == 3


def test_styled_text_ignores_ansi():
    assert visible_width(click.style("hi", fg="red", bold=True)) == 2


def test_empty():
    assert visible_width("") == 0
'''
