"""Offline, specification-reviewed CounterProof experiment.

This compares two complete hidden-test patches. It does not generate tests, judge
semantic correctness, edit tasks, or replace Harbor. Only a known wrong control
that passes the old suite and explicitly fails a mapped new assertion counts as
an improvement. Run in a trusted disposable environment; patches execute code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

from . import gates
from .atomic import atomic_text
from .calibrate import touched_tests


def evaluate(repo, patch, tests, cmd):
    ws = gates.fresh_copy(repo)
    try:
        if not gates.apply_patch(ws, patch) or not gates.apply_patch(ws, tests):
            return {}
        return gates.run_tests(ws, cmd)
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)


def compare(repo, reference, alternative, old_tests, new_tests, controls, requirements, cmd):
    """Requirements: {requirement_id: [new JUnit IDs]}; controls: [(id, requirement_id, patch)].

    Mapping and correctness of controls are inputs reviewed by a human or an
    independent reviewer, not proven by this experiment. Old test IDs must be
    retained, but test-ID equality alone does not prove old assertions unchanged.
    """
    if not reference.strip() or not alternative.strip() or reference == alternative:
        raise ValueError('two distinct nonempty correct control patches required')
    if not requirements or any(not isinstance(v, list) or not v or not all(isinstance(t, str) and t for t in v) for v in requirements.values()):
        raise ValueError('nonempty requirement-to-test mapping required')
    if not controls or len({c[0] for c in controls}) != len(controls):
        raise ValueError('unique wrong control IDs required')
    if any(c[1] not in requirements or not c[2].strip() for c in controls):
        raise ValueError('each wrong control must target a mapped requirement')
    if any(touched_tests(p) for p in [reference, alternative, *(c[2] for c in controls)]):
        raise ValueError('control patches may not modify tests or runner configuration')
    start = time.perf_counter()
    old_ref, new_ref = (evaluate(repo, reference, t, cmd) for t in (old_tests, new_tests))
    old_alt, new_alt = (evaluate(repo, alternative, t, cmd) for t in (old_tests, new_tests))
    old_ids, new_ids = set(old_ref), set(new_ref)
    added = new_ids - old_ids
    mapped = {t for ids in requirements.values() for t in ids}
    checks = {
        'reference_passes_both': bool(old_ids and new_ids) and all(old_ref.values()) and all(new_ref.values()),
        'old_test_ids_retained': bool(old_ids) and old_ids <= new_ids,
        'alternative_passes_both': bool(old_ids and new_ids) and set(old_alt) == old_ids and set(new_alt) == new_ids and all(old_alt.values()) and all(new_alt.values()),
        'new_assertions_mapped': bool(added) and mapped == added,
        'new_reference_repeatable': bool(new_ids) and evaluate(repo, reference, new_tests, cmd) == new_ref,
    }
    rows = []
    for name, rule, patch in controls:
        before = evaluate(repo, patch, old_tests, cmd)
        after = evaluate(repo, patch, new_tests, cmd)
        survivor = bool(old_ids) and set(before) == old_ids and all(before.values())
        witnesses = sorted(t for t in requirements[rule] if t in added and after.get(t) is False)
        # No reward for a crashed run or missing test IDs; isolate the intended defect.
        caught = survivor and set(after) == new_ids and all(after.get(t) is True for t in old_ids) and bool(witnesses)
        rows.append({'id': name, 'requirement': rule, 'old_survivor': survivor,
                     'new_witnesses': witnesses, 'strengthened': caught,
                     'patch_sha256': hashlib.sha256(patch.encode()).hexdigest()})
    checks['all_mapped_requirements_have_witnesses'] = {r['requirement'] for r in rows if r['strengthened']} == set(requirements)
    checks['all_controls_strengthened'] = all(r['strengthened'] for r in rows)
    return {'valid_experiment': all(checks.values()), 'checks': checks, 'controls': rows,
            'old_test_count': len(old_ids), 'new_test_count': len(new_ids),
            'requirements': requirements, 'elapsed_seconds': round(time.perf_counter()-start, 3),
            'hashes': {k: hashlib.sha256(v.encode()).hexdigest() for k,v in
                       [('reference', reference), ('alternative', alternative), ('old_tests', old_tests), ('new_tests', new_tests)]},
            'limitations': 'Control semantics and mapping require independent review; not an official reward.'}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('checkout','reference','alternative','old-tests','new-tests','manifest','out'):
        p.add_argument('--'+key, required=True, type=Path)
    p.add_argument('--cmd', nargs='+', default=[sys.executable,'-m','pytest','-q','--junitxml={junit}'])
    a = p.parse_args(argv)
    manifest = json.loads(a.manifest.read_text(encoding='utf-8'))
    controls = [(c['id'], c['requirement'], (a.manifest.parent / c['patch']).read_text(encoding='utf-8')) for c in manifest['controls']]
    result = compare(a.checkout, a.reference.read_text(encoding='utf-8'), a.alternative.read_text(encoding='utf-8'),
                     a.old_tests.read_text(encoding='utf-8'), a.new_tests.read_text(encoding='utf-8'), controls, manifest['requirements'], a.cmd)
    atomic_text(a.out, json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    return 0 if result['valid_experiment'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
