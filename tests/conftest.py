import pytest


@pytest.fixture(autouse=True)
def isolate_state_and_provider(monkeypatch,tmp_path):
    monkeypatch.setenv('TZ_REVIEW_STATE_DIR',str(tmp_path/'state'))
    monkeypatch.setenv('TZ_REVIEW_LITE_INTERVAL_S','0')
    monkeypatch.delenv('GEMINI_THINKING_LEVEL',raising=False)
    monkeypatch.delenv('TZ_REVIEW_OFFLINE',raising=False)
