import json

session_json_path = r"C:\Users\MaiThanhChu\AppData\Roaming\mk-studio-v2\data\tool_sessions\download_crop\session_bc04eccb58cc45aab325a39b21f6c7f7\session.json"
with open(session_json_path, "r", encoding="utf-8") as f:
    session = json.load(f)

print("Keys in session:", list(session.keys()))
for k in ["cuts", "excluded_sections", "stitched_height", "cropped_files"]:
    if k in session:
        val = session[k]
        if isinstance(val, list):
            print(f"{k}: list with {len(val)} items. First 5: {val[:5]}")
        else:
            print(f"{k}: {val}")
