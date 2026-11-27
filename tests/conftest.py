import pytest


@pytest.fixture(autouse=True)
def isolate_state_and_provider(monkeypatch,tmp_path):
    monkeypatch.setenv('TZ_REVIEW_STATE_DIR',str(tmp_path/'state'))
    monkeypatch.delenv('TZ_REVIEW_OFFLINE',raising=False)
