import json

with open(r'C:\MK_Studio\Cropped\debug_watermark_run20\results.json', 'r', encoding='utf-8') as f:
    res = json.load(f)

for fn, d in res.items():
    boxes = d['boxes']
    labels = d['labels']
    print(f"=== {fn} ({len(boxes)} watermarks) ===")
    for b, l in zip(boxes, labels):
        ymin, xmin, ymax, xmax = b
        w = xmax - xmin
        h = ymax - ymin
        print(f"  - [{l}] at [y:{ymin}..{ymax}, x:{xmin}..{xmax}], size: {w}x{h}")

