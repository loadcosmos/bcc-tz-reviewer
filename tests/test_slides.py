import pytest
from scripts.build_slides import render_template


def test_hidden_team_is_optional_but_visible_fields_remain_required():
    template='<section class="slide"><h1>ТЗ</h1>\n  <div class="footer-meta" data-team-signature>Подпись {{team}}</div>\n<p>{{repo_url}}</p></section>'
    values={'draft':False,'team':'—','repo_url':'https://example.test/repo'}
    result=render_template(template,values)
    assert 'Подпись' not in result and 'data-team-signature' not in result and '—' not in result
    assert values['repo_url'] in result and 'ЧЕРНОВИК' not in result
    assert all(line==line.rstrip() for line in result.splitlines())
    with pytest.raises(ValueError,match='repo_url'):
        render_template(template,{**values,'repo_url':'—'})
