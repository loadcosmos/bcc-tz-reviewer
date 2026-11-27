import subprocess
import sys


def test_offline_cli_exits_zero_but_report_remains_partial(tmp_path):
    path=tmp_path/'input.md'; path.write_text('# Требования\nR-1: вернуть ответ за 1 секунду.')
    out=tmp_path/'out.md'
    result=subprocess.run([sys.executable,'-m','tz_review.cli',str(path),'--no-llm','-o',str(out)],capture_output=True,text=True)
    assert result.returncode==0
    assert 'partial' in result.stdout
    assert out.with_suffix('.json').exists()


def test_offline_cli_failed_input_still_exits_one(tmp_path):
    result=subprocess.run([sys.executable,'-m','tz_review.cli',str(tmp_path/'absent.md'),'--no-llm','-o',str(tmp_path/'out.md')],capture_output=True,text=True)
    assert result.returncode==1
    assert 'failed' in result.stdout
