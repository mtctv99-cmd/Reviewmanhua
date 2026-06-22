import json

path = r"D:\OneDrive - MSFT\1. Manhwa\Luân Hồi Của Bất Tử Vương\project\1-50part1.mk"
with open(path, 'r', encoding='utf-8') as f:
    d = json.load(f)

data = d.get('data', [])
if data:
    f0 = data[0]
    print("Frame 0 columns:")
    for j, val in enumerate(f0):
        print(f"  Col {j}: {type(val).__name__} = {repr(str(val))[:150]}")
