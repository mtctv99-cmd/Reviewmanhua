import json, sqlite3

P = 'test_output/benchmark_narra_lan_gemini-3.8-flash_copilot-chat_f50_b3_stateless.json'
d = json.load(open(P, encoding='utf-8'))
cast = {r[0] for r in sqlite3.connect('test_output/bench_story_copy.db').execute(
    "select id from characters where story_id=?", (d['source_story_id'],))}
print('story', d['source_story_id'], 'frames', len(d['results']))
print('cast', cast)

turns = unk = with_id = 0
bad_ids = []
entity_ids = []
empty_ids = []
addressed_not_visible = []
for r in d['results']:
    vis = set(r['characters_visible'])
    for n in r['speaker_meta']:
        turns += 1
        cid = n['char_id']
        if cid:
            with_id += 1
            if cid not in cast:
                bad_ids.append((r['frame_index'], cid))
        else:
            empty_ids.append((r['frame_index'], n['index'], n['name'], n['source'], n['status']))
        if n['status'] == 'unknown':
            unk += 1
        a = n.get('addressed', '').strip()
        if a and a not in vis:
            addressed_not_visible.append((r['frame_index'], n['index'], n['name'], '->', a, sorted(vis)))
    for c in r['characters']:
        if c['id'] not in cast:
            entity_ids.append((r['frame_index'], c['id']))

print('turns', turns, 'with_id', with_id, f'{with_id/turns:.1%}', 'unknown', unk,
      f'{unk/turns:.1%}', 'resolved_not_unknown', f'{(turns-unk)/turns:.1%}')
print('char_id NOT in cast:', bad_ids)
print('empty char_id:', empty_ids)
print('frame character ids NOT in cast:', len(entity_ids), entity_ids)
print('addressed_not_in_frame:', addressed_not_visible)

# speaker says X, quote addresses Y=X -> self-address heuristic
import re
for r in d['results']:
    for n in r['speaker_meta']:
        if n['addressed'] and n['addressed'] == n['name']:
            print('SELF-ADDRESS? F%d idx%d %s addressed=%s' % (r['frame_index'], n['index'], n['name'], n['addressed']))
