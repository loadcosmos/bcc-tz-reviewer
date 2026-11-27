from tests.fixtures import fake_result
from tz_review import api
from tz_review.models import ReviewResult


def test_fake_result_structure():
    assert isinstance(fake_result(), ReviewResult)


def test_offline_pipeline_and_save(tmp_path, monkeypatch):
    monkeypatch.setenv('TZ_REVIEW_OFFLINE','1')
    result = api.review('examples/requirements.md')
    assert result.passport.status == 'partial'
    assert result.passport.llm_calls == 0
    assert len(result.checklist) == 14
    assert result.verdict.development == 'no'
    out = tmp_path/'report.md'
    api.save(result,str(out))
    assert ReviewResult.model_validate_json(out.with_suffix('.json').read_text()) == result
    assert 'Подготовлено ИИ-агентом' in out.read_text()


def test_missing_input_has_failed_passport():
    result = api.review('/nonexistent/input.md')
    assert result.passport.status == 'failed'
    assert result.verdict.development == 'no'


def test_rendering_escapes_active_input():
    result = fake_result()
    result.blocks[1].text = '<script>alert(1)</script> ![x](https://host/pixel) https://host/track'
    text = api.render_markdown(result)
    assert '<script>' not in text
    assert '![x](' not in text
    from markdown_it import MarkdownIt
    html = MarkdownIt('commonmark',{'html':True,'linkify':True}).enable('linkify').render(text)
    assert '<script>' not in html
    assert '<img' not in html
    assert 'href="https://host' not in html
