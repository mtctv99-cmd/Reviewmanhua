use std::path::{Path, PathBuf};

pub struct MediaPathResolver;

impl MediaPathResolver {
    pub fn resolve(
        input: &str,
        project_file: Option<&Path>,
        workspace_root: Option<&Path>,
        extra_roots: &[PathBuf],
    ) -> Option<PathBuf> {
        let input = input.trim();
        if input.is_empty() {
            return None;
        }

        // Try direct path first
        let path = Path::new(input);
        if path.is_absolute() && path.exists() {
            return Some(path.to_path_buf());
        }

        // Fix Windows drive prefix mangling
        let fixed = Self::fix_windows_path(input);
        let path = Path::new(&fixed);
        if path.is_absolute() && path.exists() {
            return Some(path.to_path_buf());
        }

        // Try relative to project file
        if let Some(pf) = project_file {
            if let Some(project_dir) = pf.parent() {
                let candidate = project_dir.join(input);
                if candidate.exists() {
                    return Some(candidate);
                }
            }
        }

        // Try relative to workspace root
        if let Some(ws) = workspace_root {
            let candidate = ws.join(input);
            if candidate.exists() {
                return Some(candidate);
            }
        }

        // Try extra roots
        for root in extra_roots {
            let candidate = root.join(input);
            if candidate.exists() {
                return Some(candidate);
            }
        }

        // Try fuzzy filename search in extra roots
        if let Some(filename) = Path::new(input).file_name() {
            for root in extra_roots {
                if let Some(found) =
                    Self::find_by_filename(root, filename.to_str().unwrap_or_default())
                {
                    return Some(found);
                }
            }
        }

        None
    }

    fn fix_windows_path(path: &str) -> String {
        let normalized = path.replace('\\', "/");
        let mut chars = normalized.chars();
        if let (Some(drive), Some(':'), Some(next)) = (chars.next(), chars.next(), chars.next()) {
            if drive.is_ascii_alphabetic() && next != '/' {
                let rest: String = chars.collect();
                return format!("{}:/{}{}", drive, next, rest);
            }
        }
        normalized
    }

    fn find_by_filename(root: &Path, filename: &str) -> Option<PathBuf> {
        if !root.exists() {
            return None;
        }
        Self::walk_find(root, filename, 3)
    }

    fn walk_find(dir: &Path, filename: &str, depth: u32) -> Option<PathBuf> {
        if depth == 0 {
            return None;
        }
        if let Ok(entries) = std::fs::read_dir(dir) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.is_file() {
                    if let Some(name) = path.file_name() {
                        if name.to_str().unwrap_or_default() == filename {
                            return Some(path);
                        }
                    }
                } else if path.is_dir() {
                    if let Some(found) = Self::walk_find(&path, filename, depth - 1) {
                        return Some(found);
                    }
                }
            }
        }
        None
    }

    pub fn resolve_media_path(
        input: &str,
        project_file: Option<&Path>,
        workspace_root: Option<&Path>,
    ) -> Option<PathBuf> {
        Self::resolve(input, project_file, workspace_root, &[])
    }
}
