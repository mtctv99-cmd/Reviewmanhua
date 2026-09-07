import os
import json
from PIL import Image

session_json_path = r"C:\Users\MaiThanhChu\AppData\Roaming\mk-studio-v2\data\tool_sessions\download_crop\session_bc04eccb58cc45aab325a39b21f6c7f7\session.json"
with open(session_json_path, "r", encoding="utf-8") as f:
    session = json.load(f)

files = session["downloaded_files"]
print(f"Total downloaded files in session: {len(files)}")
for f in files[:10]:
    print(f"  #{f['index']}: {f['name']} ({f['width']}x{f['height']}) -> exists: {os.path.exists(f['path'])}")
