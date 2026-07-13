import json, urllib.request
d = json.loads(urllib.request.urlopen("http://127.0.0.1:8765/projects/current", timeout=5).read())
frames = d.get("data", {}).get("frames", [])
print(f"Total frames: {len(frames)}")
for i, f in enumerate(frames[:3]):
    print(f"Frame {i}: index={f.get('index')} text={str(f.get('text',''))[:80]}")
