from __future__ import annotations

import pytest

from tests.fixtures import fake_result
from tz_review import api
from tz_review.models import ReviewResult


def test_fake_result_structure():
    result = fake_result()
    assert isinstance(result, ReviewResult)
    assert len(result.blocks) == 3
    assert len(result.requirements) == 2
    assert len(result.findings) == 2
    assert len(result.questions) == 2
    assert any(q.blocking for q in result.questions)
    assert not all(q.blocking for q in result.questions)
    assert result.verdict.development == "partial"
    assert result.verdict.testing == "no"


def test_api_stubs():
    with pytest.raises(NotImplementedError):
        api.review("dummy.md")

    with pytest.raises(NotImplementedError):
        api.render_markdown(fake_result())

    with pytest.raises(NotImplementedError):
        api.save(fake_result(), "dummy.md")
