import json
import subprocess
import sys
from pathlib import Path

import pytest
from tf import gates, harbor_run, counterproof
from tf.atomic import atomic_writer


def test_atomic_write_preserves_previous_checkpoint(tmp_path):
    p = tmp_path / 'state.json'; p.write_text('old')
    with pytest.raises(RuntimeError):
        with atomic_writer(p) as f:
            f.write('partial'); raise RuntimeError('interrupt')
    assert p.read_text() == 'old'
    assert list(tmp_path.iterdir()) == [p]


def test_invalid_junit_and_nonzero_exit_fail_closed(tmp_path):
    cmd = [sys.executable, '-c', 'import pathlib,sys; pathlib.Path(sys.argv[1]).write_text("<bad>")', '{junit}']
    assert gates.run_tests(tmp_path, cmd) == {}
    cmd[2] = 'import pathlib,sys; pathlib.Path(sys.argv[1]).write_text(\'<testsuite><testcase classname="a" name="b"/></testsuite>\'); sys.exit(2)'
    assert gates.run_tests(tmp_path, cmd) == {}


def test_harbor_stale_reward_and_failed_process(tmp_path, monkeypatch):
    stale = tmp_path / 'nop' / 'verifier'; stale.mkdir(parents=True); (stale / 'reward.txt').write_text('1')
    real = subprocess.Popen
    def fake(cmd, **kw):
        return real([sys.executable, '-c', 'raise SystemExit(1)'], **kw)
    monkeypatch.setattr(harbor_run.subprocess, 'Popen', fake)
    result = harbor_run.run(tmp_path, 'nop', tmp_path)
    assert result['reward'] is None and result['exit'] == 1


def test_counterproof_distinguishes_defects_from_crashes(monkeypatch, tmp_path):
    old, new = {'a': True}, {'a': True, 'b': True}
    def evaluate(repo, patch, tests, cmd):
        if patch == 'wrong' and tests == 'new': return {'a': True, 'b': False}
        return old if tests == 'old' else new
    monkeypatch.setattr(counterproof, 'evaluate', evaluate)
    args = (tmp_path, 'ref', 'alt', 'old', 'new', [('w','R1','wrong')], {'R1':['b']}, [])
    assert counterproof.compare(*args)['valid_experiment']
    def crash(repo, patch, tests, cmd):
        if patch == 'wrong' and tests == 'new': return {}
        return evaluate(repo, patch, tests, cmd)
    monkeypatch.setattr(counterproof, 'evaluate', crash)
    assert not counterproof.compare(*args)['valid_experiment']


def test_failed_calibration_preserves_original_regression_set(tmp_path, monkeypatch):
    tests = tmp_path / 'tests'; tests.mkdir()
    p2p = [f'a::{i}' for i in range(100)]
    (tests / 'pass_to_pass.json').write_text(json.dumps(p2p))
    (tests / 'fail_to_pass.json').write_text(json.dumps(['f::x']))
    (tests / 'harbor_validation.json').write_text('{}')
    xml = tmp_path / 'junit.xml'
    def fake(task, agent, out):
        xml.write_text('<testsuite>'+''.join(f'<testcase classname="a" name="{i}"/>' for i in range(97))+'</testsuite>')
        return {'reward': 0.0, 'junit': str(xml)}
    monkeypatch.setattr(harbor_run, 'run', fake)
    r = harbor_run.calibrate(tmp_path)
    assert not r['ok']
    assert json.loads((tests / 'pass_to_pass.json').read_text()) == p2p
    assert json.loads((tests / 'pass_to_pass_original.json').read_text()) == p2p
    assert not (tests / 'harbor_validation.json').exists()


from test_factory import task, diff_of, REF_SRC, WEAK_TESTS, STRONG_TESTS, CMD


def test_counterproof_real_execution(task, monkeypatch):
    monkeypatch.setenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', '1')
    alternative = diff_of(task['broken'], lambda ws: (ws/'mathx.py').write_text((ws/'mathx.py').read_text()+REF_SRC.replace('n < 10','10 > n')))
    # isolate one requirement: add a boundary assertion, retain the original weak test verbatim
    new = diff_of(task['broken'], lambda ws: (ws/'tests'/'test_bucket.py').write_text(WEAK_TESTS+'\ndef test_boundary():\n    assert bucket(10) == "big"\n'))
    report = counterproof.compare(task['broken'], task['ref'], alternative, task['weak'], new,
                                  [('off-by-one','R1',task['wrong'])], {'R1':['tests.test_bucket::test_boundary']}, CMD)
    assert report['valid_experiment'], report


def test_inconclusive_adversary_is_not_counted_as_caught(tmp_path, monkeypatch):
    monkeypatch.setattr(gates, 'score_observed', lambda *args: None)
    report, passed = gates.adversarial_report(tmp_path, ['invalid'], [], ['x'], '', 0.25)
    assert not passed and report['inconclusive'] == [0]


def test_noop_uses_current_baseline_not_extra_workspace(monkeypatch, tmp_path):
    runs = iter([{'f': False, 'r': True}, {'f': True, 'r': True}, {'f': True, 'r': True}])
    monkeypatch.setattr(gates, 'fresh_copy', lambda _: tmp_path/'workspace'/'repo')
    monkeypatch.setattr(gates, 'apply_patch', lambda *args: True)
    monkeypatch.setattr(gates, 'run_tests', lambda *args: next(runs))
    monkeypatch.setattr(gates, 'mutants', lambda *args: [])
    report = gates.validate(tmp_path, 'ref', [], test_patch='tests')
    assert report['gates']['G5_nop_scores_zero']
    with pytest.raises(StopIteration): next(runs)
