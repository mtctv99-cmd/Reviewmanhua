import requests
r = requests.get(
    "http://192.168.1.117:20128/v1/models",
    headers={"Authorization": "Bearer sk-d4b7b2f769dd55f8-lfcyld-cb71b1e3"},
)
data = r.json()
models = [m["id"] for m in data.get("data", [])]
print("Available models:")
for m in sorted(models):
    print(f"  {m}")
