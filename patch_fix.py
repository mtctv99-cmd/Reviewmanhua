import re

file_path = "app_backend/services/tts_service.py"
with open(file_path, "r", encoding="utf-8") as f:
    content = f.read()

content = content.replace("cancel_check=None,\\n    ) -> dict[str, Any]:", "cancel_check=None,\\n    ) -> AsyncGenerator[dict[str, Any], None]:")

# Check if it was replaced
if "def run_stream(" in content and "-> AsyncGenerator[dict[str, Any], None]:" in content:
    print("Replaced successfully")
else:
    # use regex
    content = re.sub(r"(async def run_stream.*?\) -> )dict\[str, Any\]:", r"\1AsyncGenerator[dict[str, Any], None]:", content, flags=re.DOTALL)

with open(file_path, "w", encoding="utf-8") as f:
    f.write(content)

