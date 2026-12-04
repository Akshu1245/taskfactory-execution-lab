"""Build the pipeline-test fixture task (NOT a sample output).
Usage: python export_fixture.py OUTDIR CA|- CLICK_CHECKOUT VENV_PYTHON"""
import sys, subprocess, pathlib, shutil
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests/fixtures"))
from tf import gates, harbor_export
from visible_width import REF_SRC, TESTS
if len(sys.argv) < 5:
    raise SystemExit(__doc__)
click, py = pathlib.Path(sys.argv[3]), sys.argv[4]
def diff(edit):
    ws = gates.fresh_copy(click); edit(ws)
    subprocess.run(["git", "add", "-A"], cwd=ws, check=True)
    d = subprocess.run(["git", "diff", "--cached"], cwd=ws, capture_output=True, text=True).stdout
    shutil.rmtree(ws.parent); return d
ref = diff(lambda ws: (ws / "src/click/utils.py").write_text((ws / "src/click/utils.py").read_text() + REF_SRC))
tp = diff(lambda ws: (ws / "tests/test_feature_visible_width.py").write_text(TESTS))
cmd = ["env", "PYTHONPATH=src", py, "-m", "pytest", "-q", "-p", "no:cacheprovider",
       "--continue-on-collection-errors", "tests", "--junitxml={junit}"]
rep = gates.validate(click, ref, cmd, test_patch=tp)
t = harbor_export.export(pathlib.Path(sys.argv[1]), "fixture-visible-width",
    instruction="# Add `click.utils.visible_width`\n\nPipeline test fixture.\n", ref_patch=ref,
    feature_tests={"test_feature_visible_width.py": TESTS}, f2p=rep["fail_to_pass"], p2p=rep["pass_to_pass"],
    repo_dir=click, repo_url="https://github.com/pallets/click.git",
    base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1", license_id="BSD-3-Clause",
    extra_ca=pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] != "-" else None)
print(t)
