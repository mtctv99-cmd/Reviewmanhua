const fs = require("fs");
const path = "app_backend/services/download_crop/service.py";
let content = fs.readFileSync(path, "utf-8");

const oldBlock = [
    "        return _suggest.suggest_crop(",
    "            session_id=session_id,",
    "            downloaded_files=downloaded_files,",
    "            tier=tier,",
    "            stitched_cache=self._stitched_cache,",
    "        )",
].join("\n");

const newBlock = [
    "        import asyncio",
    "",
    "        progress_callback = None",
    "        if self._event_hub is not None:",
    "            async def _on_suggest_progress(current: int, total: int, message: str):",
    '                await self._event_hub.publish("crop:suggest_progress", {',
    '                    "session_id": session_id,',
    '                    "current": current,',
    '                    "total": total,',
    '                    "message": message,',
    "                })",
    "            progress_callback = lambda c, t, m: asyncio.run_coroutine_threadsafe(",
    "                _on_suggest_progress(c, t, m),",
    "                self._event_hub._loop,",
    "            ) if self._event_hub._loop else None",
    "",
    "        return _suggest.suggest_crop(",
    "            session_id=session_id,",
    "            downloaded_files=downloaded_files,",
    "            tier=tier,",
    "            stitched_cache=self._stitched_cache,",
    "            progress_callback=progress_callback,",
    "        )",
].join("\n");

if (content.includes(oldBlock)) {
    content = content.replace(oldBlock, newBlock);
    fs.writeFileSync(path, content, "utf-8");
    console.log("Replaced OK");
} else {
    console.log("NO MATCH");
}
