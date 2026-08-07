#!/usr/bin/env python3
import sqlite3
conn = sqlite3.connect('D:/MK Studio v1 - Copy/data/story_context/story_context.db')
cur = conn.cursor()
cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
for t in cur.fetchall():
    print(t[0])
conn.close()
