$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    npm run typecheck
    if ($LASTEXITCODE -ne 0) { throw "Typecheck failed" }
    npm test
    if ($LASTEXITCODE -ne 0) { throw "Frontend tests failed" }
    cargo test --manifest-path src-tauri/Cargo.toml --lib
    if ($LASTEXITCODE -ne 0) { throw "Rust regression tests failed" }
    git diff --check
    if ($LASTEXITCODE -ne 0) { throw "Diff check failed" }
} finally { Pop-Location }
