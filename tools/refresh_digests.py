"""Refresh the tooling digests stored in the reusable workflows. Usage: python tools/refresh_digests.py HEAD [--write], from the repo root, after committing the tool change."""
import io, pathlib, re, subprocess, sys, tarfile, tempfile, textwrap
ref = sys.argv[1]
with tempfile.TemporaryDirectory() as t:
    root = pathlib.Path(t)
    tarfile.open(fileobj=io.BytesIO(subprocess.check_output(['git', '-c', 'core.autocrlf=false', 'archive', ref]))).extractall(root, filter='data')
    for name in ('pack-lint.yml', 'pack-release.yml'):
        text = (root / '.github/workflows' / name).read_text(encoding='utf-8')
        body = textwrap.dedent(re.search(r"( *def canonical.*?digest\.update[^\n]*)", text, re.S).group(1))
        scope = dict(root=root); exec('import hashlib, pathlib\n' + body, scope)
        new, old = scope['digest'].hexdigest(), re.search(r'TOOLING_CONTENT_SHA: (\w{64})', text).group(1)
        print(name, 'ok' if new == old else f'{old[:8]} -> {new[:8]}')
        if '--write' in sys.argv and new != old:
            p = pathlib.Path('.github/workflows') / name; b = p.read_bytes(); assert b.count(old.encode()) == 2; p.write_bytes(b.replace(old.encode(), new.encode()))
