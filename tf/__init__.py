import os
import sys

if sys.version_info < (3, 11):  # tomllib (stdlib) is required by tf.router
    raise SystemExit(f"taskfactory needs Python 3.11+, found {sys.version.split()[0]}")

# Every git call this package makes must produce machine-readable output no matter how the
# user's or judge's git is configured (color.ui=always, diff.noprefix, gpg-signed commits ...).
# GIT_CONFIG_COUNT overrides win over global/system config and are inherited by subprocesses.
_GIT_FORCE = {
    "color.ui": "false", "color.diff": "false", "diff.noprefix": "false",
    "diff.mnemonicPrefix": "false", "diff.relative": "false",
    "commit.gpgsign": "false", "core.quotePath": "true", "core.autocrlf": "false", "core.eol": "lf",
    "advice.detachedHead": "false", "init.defaultBranch": "main",
}
os.environ["GIT_CONFIG_COUNT"] = str(len(_GIT_FORCE))
for _i, (_k, _v) in enumerate(_GIT_FORCE.items()):
    os.environ[f"GIT_CONFIG_KEY_{_i}"] = _k
    os.environ[f"GIT_CONFIG_VALUE_{_i}"] = _v
