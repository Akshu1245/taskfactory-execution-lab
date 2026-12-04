import hashlib
import json
import urllib.request
import urllib.error
import pytest
from tf import dashboard, studio


def test_artifact_bounds_and_hash(tmp_path):
    p = tmp_path / 'candidates' / 'feat-1'; p.mkdir(parents=True)
    f = p / 'ref.diff'; f.write_bytes(b'+hello\n')
    a = studio.artifact(tmp_path, 'candidate', 'feat-1', 'ref.diff')
    assert a['sha256'] == hashlib.sha256(b'+hello\n').hexdigest()
    f.write_bytes(b'x' * (studio.LIMIT + 1))
    a = studio.artifact(tmp_path, 'candidate', 'feat-1', 'ref.diff')
    assert a['truncated'] and a['sha256'] is None and len(a['text']) == studio.LIMIT
    for name, file in [('../x','ref.diff'),('feat-1','../../secret'),('feat-1','.env')]:
        with pytest.raises(ValueError): studio.artifact(tmp_path,'candidate',name,file)


def test_symlink_rejected(tmp_path):
    p = tmp_path / 'candidates' / 'feat-1'; p.mkdir(parents=True)
    target = tmp_path / 'secret'; target.write_text('secret')
    try: (p / 'ref.diff').symlink_to(target)
    except OSError: pytest.skip('symlinks unavailable')
    with pytest.raises(ValueError): studio.artifact(tmp_path,'candidate','feat-1','ref.diff')


def test_http_readonly_and_host(tmp_path):
    p = tmp_path / 'candidates' / 'feat-1'; p.mkdir(parents=True)
    (p / 'ref.diff').write_text('<script>bad()</script>')
    dashboard.emit(tmp_path,'implement','feat-1')
    srv, port = dashboard.start_background(tmp_path, 18770)
    base = f'http://127.0.0.1:{port}'
    try:
        with urllib.request.urlopen(base+'/api/artifact?kind=candidate&name=feat-1&file=ref.diff') as r:
            assert json.load(r)['text'] == '<script>bad()</script>'
            assert r.headers['X-Content-Type-Options']=='nosniff'
        for path, code in [('/api/artifact?kind=candidate&name=..&file=ref.diff',400),('/missing',404)]:
            with pytest.raises(urllib.error.HTTPError) as e: urllib.request.urlopen(base+path)
            assert e.value.code==code
        with pytest.raises(urllib.error.HTTPError) as e: urllib.request.urlopen(urllib.request.Request(base+'/',headers={'Host':'evil.example'}))
        assert e.value.code==403
        with pytest.raises(urllib.error.HTTPError) as e: urllib.request.urlopen(urllib.request.Request(base+'/',data=b'x'))
        assert e.value.code==501
    finally: srv.shutdown(); srv.server_close()
