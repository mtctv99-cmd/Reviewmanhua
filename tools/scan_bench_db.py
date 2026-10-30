import sqlite3, glob, os

paths = glob.glob('test_output/**/*.db', recursive=True)
paths.append(os.path.join(os.environ['APPDATA'], 'mk-studio-v2', 'story_context.db'))
for p in paths:
    try:
        uri = 'file:' + p.replace(os.sep, '/') + '?mode=ro'
        c = sqlite3.connect(uri, uri=True)
        n = c.execute("select count(*) from characters where story_id like '%thiet_cot%'").fetchone()[0]
        if n:
            print(p, n)
    except Exception:
        pass
