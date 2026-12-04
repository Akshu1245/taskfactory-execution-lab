"""Repeat official nop/oracle runs without changing task packages. No model calls.

Example: python -m tf.stability --tasks .run-workspace-challenger/out/tasks --out .run-workspace-challenger/stability --trials 3
Requires Harbor/Docker. A failed/inconclusive trial never counts as stable.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import tempfile
import time
from . import evidence, harbor_run
from .atomic import atomic_text


def repeat(tasks, out, trials, runner=None):
    runner = runner or harbor_run.run
    if trials < 2 or trials > 10:
        raise ValueError('trials must be 2..10')
    tasks = [Path(t).resolve() for t in tasks]
    if not tasks or len({t.name for t in tasks}) != len(tasks):
        raise ValueError('unique task names required')
    out = Path(out).resolve()
    if any(out.is_relative_to(t) for t in tasks):
        raise ValueError('out must be outside task packages')
    out.mkdir(parents=True, exist_ok=False)
    raw = out/'captures'; raw.mkdir()
    old = os.environ.get('TF_EVIDENCE_DIR'); os.environ['TF_EVIDENCE_DIR'] = str(raw)
    results = []
    def persist(complete):
        expected = len(tasks)*trials*2
        stable = complete and len(results)==expected and all(r['ok'] for r in results)
        doc = {'complete':complete, 'stable':stable, 'planned_trials':expected, 'observed_trials':len(results), 'tasks':[t.name for t in tasks], 'trials_per_agent':trials, 'results':results, 'note':'Actual trial outcomes, not a replacement for official task validation. Hashes require trusted sealing.'}
        atomic_text(out/'stability.json',json.dumps(doc,indent=2)); return doc
    persist(False)
    try:
        with tempfile.TemporaryDirectory(prefix='tf-stability-') as temp:
            for task in tasks:
                for i in range(trials):
                    for agent, expected in [('nop',0.0),('oracle',1.0)]:
                        before=set(raw.iterdir()); started=time.monotonic()
                        try:
                            result=runner(task,agent,Path(temp))
                        except Exception as exc:
                            result={'reward':None,'exit':None,'exceptions':[type(exc).__name__]}
                        captures=list(set(raw.iterdir())-before)
                        cap = captures[0] if len(captures)==1 else None
                        consistent=bool(cap and evidence.verify_capture(cap))
                        # Require one real JUnit per official run, even if reward was observed.
                        junit = list((cap/'raw').rglob('junit.xml')) if cap else []
                        try:
                            junit_ok=len(junit)==1 and bool(harbor_run.junit_status(str(junit[0])))
                        except (OSError, ValueError, harbor_run.ET.ParseError):
                            junit_ok=False
                        reward=result.get('reward'); ok=type(reward) in (int,float) and reward==expected and result.get('exit')==0 and consistent and junit_ok
                        results.append({'task':task.name,'trial':i+1,'agent':agent,'expected':expected,'reward':reward,'exit':result.get('exit'),'exceptions':result.get('exceptions',[]),'raw_capture':cap.name if cap else None,'hash_consistent':consistent,'junit_observed':junit_ok,'seconds':round(time.monotonic()-started,3),'ok':ok})
                        persist(False)
        return persist(True)
    finally:
        if old is None: os.environ.pop('TF_EVIDENCE_DIR',None)
        else: os.environ['TF_EVIDENCE_DIR']=old


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--tasks',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--trials',type=int,default=3)
    a=p.parse_args(argv)
    tasks=sorted(t for t in a.tasks.iterdir() if (t/'task.toml').is_file())
    if len(tasks)!=5:
        p.error('competition stability run requires exactly five task packages')
    doc=repeat(tasks,a.out,a.trials)
    print(f"{sum(r['ok'] for r in doc['results'])}/{doc['planned_trials']} matching observed trials with raw evidence")
    return 0 if doc['stable'] else 2

if __name__=='__main__':
    raise SystemExit(main())
