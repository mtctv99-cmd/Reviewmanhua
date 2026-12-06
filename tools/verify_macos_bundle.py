"""Reject non-Intel Mach-O resources or binaries requiring newer macOS."""
import pathlib
import re
import subprocess
import sys

app = pathlib.Path(sys.argv[1])
assert app.is_dir(), app
count = 0
for path in app.rglob('*'):
    if not path.is_file():
        continue
    kind = subprocess.check_output(['file', '-L', '-b', str(path)], text=True)
    if 'Mach-O' not in kind:
        continue
    count += 1
    assert 'x86_64' in kind, f'Not Intel: {path}: {kind}'
    load = subprocess.check_output(['otool', '-arch', 'x86_64', '-l', str(path)], text=True)
    versions = re.findall(r'cmd LC_BUILD_VERSION\b[\s\S]*?\bminos\s+(\d+[.\d]*)', load)
    versions += re.findall(r'cmd LC_VERSION_MIN_MACOSX\b[\s\S]*?\bversion\s+(\d+[.\d]*)', load)
    assert versions, f'Missing deployment metadata: {path}'
    for version in versions:
        parts = list(map(int, version.split('.')))
        assert tuple((parts + [0, 0, 0])[:3]) <= (14, 0, 0), f'Requires macOS {version}: {path}'
assert count, 'No Mach-O binaries found'
print(f'Verified {count} Intel Mach-O files with minimum macOS <=14')
