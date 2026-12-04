import json
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from tf import observe, evidence, router, gates, featuregen, run_factory


def test_provider_real_pipe_stream_and_result(tmp_path, monkeypatch):
    monkeypatch.setenv('TF_TRACE_DIR', str(tmp_path))
    sid = 'a'*32
    code = 'import sys,time; print("first",flush=True); time.sleep(0.6); print("last"); print("err",file=sys.stderr); sys.exit(3)'
    result = []
    t = threading.Thread(target=lambda: result.append(router._run_killable([sys.executable,'-c',code],tmp_path,5,trace_id=sid)))
    t.start()
    p = tmp_path/f'{sid}.stdout.log'
    deadline = time.monotonic()+3
    while not p.exists() and time.monotonic()<deadline:
        time.sleep(.02)
    assert p.exists() and 'first' in p.read_text()
    t.join(5)
    assert result == [(False,'first\nlast\n\n[stderr]\nerr\n')]
    assert (tmp_path/f'{sid}.stderr.log').read_text()=='err\n'


def test_provider_trace_timeout(tmp_path, monkeypatch):
    monkeypatch.setenv('TF_TRACE_DIR', str(tmp_path))
    ok, text = router._run_killable([sys.executable,'-c','import time; print("running",flush=True); time.sleep(20)'],tmp_path,3,trace_id='b'*32)
    assert not ok and 'timeout' in text
    # Under contention a child may be killed before Python starts. Live output
    # is independently asserted in the real-pipe test.
    log = tmp_path/('b'*32+'.stdout.log')
    if log.exists():
        assert log.read_text()=='running\n'


def test_source_observer_actual_edit(tmp_path, monkeypatch):
    trace = tmp_path/'trace'; trace.mkdir(); monkeypatch.setenv('TF_TRACE_DIR',str(trace))
    work=tmp_path/'work'; (work/'src').mkdir(parents=True); p=work/'src'/'x.py'; p.write_text('x=1')
    with observe.watch_workspace('c'*32,work):
        p.write_text('x=200')
        time.sleep(.9)
    rows=[json.loads(x) for f in trace.glob('events-*.jsonl') for x in f.read_text().splitlines()]
    found=[r for r in rows if r['kind']=='source.change' and r['file']=='src/x.py']
    assert found and (trace/found[-1]['artifact']).read_text()=='x=200'


def test_evidence_raw_capture_tamper_and_input_drift(tmp_path, monkeypatch):
    task=tmp_path/'task'; task.mkdir(); (task/'task.toml').write_text('original')
    job=tmp_path/'job'; job.mkdir(); v=job/'verifier'; v.mkdir(); (v/'reward.txt').write_text('1.0')
    monkeypatch.setenv('TF_EVIDENCE_DIR',str(tmp_path/'evidence'))
    dest=evidence.begin(task,'oracle'); evidence.finish(dest,task,job,{'reward':1.0})
    assert evidence.verify_capture(dest)
    (dest/'raw'/'verifier'/'reward.txt').write_text('0.0')
    assert not evidence.verify_capture(dest)
    dest2=evidence.begin(task,'oracle'); (task/'task.toml').write_text('changed')
    evidence.finish(dest2,task,job,{'reward':1.0})
    assert not evidence.verify_capture(dest2)


def test_strict_no_pruning(monkeypatch,tmp_path):
    monkeypatch.setattr(gates,'validate',lambda *a,**k:{'gates':{'G1_base_runs':True},'valid':True})
    monkeypatch.setattr(gates,'fresh_copy',lambda _:tmp_path/'ws'/'repo')
    monkeypatch.setattr(gates,'apply_patch',lambda *a:True)
    monkeypatch.setattr(gates,'run_tests',lambda *a:{'test_feature::test_required':False})
    monkeypatch.setattr(gates,'sh',lambda *a,**k:SimpleNamespace(stdout='failing'))
    monkeypatch.setattr(featuregen,'implement',lambda *a,**k:('ref2','id'))
    a=SimpleNamespace(python=sys.executable,implementer='test',strict_validation=True)
    body='def test_required():\n    assert False\n'
    rep,out,ref=featuregen._validate_with_repair(None,a,{'src_dir':'src/pkg','test_dir':'tests'},tmp_path,{},'ref',body,'tests/test_feature.py',{'repaired':False})
    assert out==body and ref=='ref2' and rep['gates']['Q1_reference_feature_suite'] is False
    assert rep['strict_review']['failing']==['test_required']


def test_strict_retention_override_rejected(monkeypatch):
    monkeypatch.setenv('TF_MIN_REGRESSION_RETAINED','0.5')
    assert run_factory.main(['--strict-validation'])==2


def test_test_suite_observed_counts(tmp_path,monkeypatch):
    monkeypatch.setenv('TF_TRACE_DIR',str(tmp_path/'trace'))
    (tmp_path/'test_x.py').write_text('def test_x():\n    assert True\n')
    got=gates.run_tests(tmp_path,[sys.executable,'-m','pytest','-q','--junitxml={junit}'])
    assert got and all(got.values())
    rows=[json.loads(l) for p in (tmp_path/'trace').glob('events-*.jsonl') for l in p.read_text().splitlines()]
    assert [r['kind'] for r in rows]==['test_suite.start','test_suite.end']
    assert rows[-1]['passed']==1 and rows[-1]['observed'] is True


def test_stability_records_actual_trials_and_null(tmp_path):
    from tf import stability
    task=tmp_path/'task'; task.mkdir(); (task/'task.toml').write_text('task')
    def runner(task,agent,job):
        cap=evidence.begin(task,agent); v=Path(job)/'verifier'; v.mkdir(exist_ok=True)
        reward=0.0 if agent=='nop' else 1.0
        (v/'reward.txt').write_text(str(reward)); (v/'junit.xml').write_text('<testsuite><testcase classname="a" name="b"/></testsuite>')
        result={'reward':reward,'exit':0}; evidence.finish(cap,task,job,result); return result
    report=stability.repeat([task],tmp_path/'repeat',2,runner)
    assert report['stable'] and report['observed_trials']==4
    report=stability.repeat([task],tmp_path/'crash',2,lambda *a:{'reward':None,'exit':1})
    assert not report['stable'] and report['observed_trials']==4 and not any(r['ok'] for r in report['results'])


def test_calibration_junit_duplicate_is_rejected(tmp_path):
    import pytest
    from tf.harbor_run import junit_status
    p=tmp_path/'junit.xml'; p.write_text('<testsuite><testcase classname="a" name="b"/><testcase classname="a" name="b"/></testsuite>')
    with pytest.raises(ValueError,match='duplicate'):
        junit_status(str(p))
