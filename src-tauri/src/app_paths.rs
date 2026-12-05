use std::io;
use std::path::PathBuf;

/// Resolve the root used for MK Studio settings, database, sessions, and diagnostics.
/// `MK_STUDIO_DATA_DIR` is an explicit opt-in override and must be absolute.
pub fn app_data_dir() -> io::Result<PathBuf> {
    resolve_app_data_dir(
        std::env::var_os("MK_STUDIO_DATA_DIR").map(PathBuf::from),
        dirs::config_dir,
    )
}

fn resolve_app_data_dir(
    override_dir: Option<PathBuf>,
    config_dir: impl FnOnce() -> Option<PathBuf>,
) -> io::Result<PathBuf> {
    if let Some(path) = override_dir {
        if !path.is_absolute() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "MK_STUDIO_DATA_DIR must be an absolute path",
            ));
        }
        return Ok(path);
    }

    config_dir()
        .map(|dir| dir.join("mk-studio-v2"))
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "Missing system config directory"))
}

#[cfg(test)]
mod tests {
    use super::resolve_app_data_dir;
    use std::path::PathBuf;

    #[test]
    fn absolute_override_is_used_without_creating_it_or_resolving_default_root() {
        let isolated = std::env::temp_dir()
            .join(format!("mk-studio-isolated-{}", uuid::Uuid::new_v4()))
            .join("app-data");
        assert!(!isolated.exists());

        let resolved = resolve_app_data_dir(Some(isolated.clone()), || None).unwrap();

        assert_eq!(resolved, isolated);
        assert!(!resolved.exists(), "resolving a data root must not create it");
    }

    #[test]
    fn relative_override_is_rejected_without_falling_back_to_user_data() {
        let result = resolve_app_data_dir(Some(PathBuf::from("relative-test-root")), || {
            panic!("invalid opt-in root must not inspect the default root")
        });

        assert_eq!(result.unwrap_err().kind(), std::io::ErrorKind::InvalidInput);
    }

    #[test]
    fn default_root_keeps_the_existing_config_directory_layout() {
        let resolved = resolve_app_data_dir(None, || Some(PathBuf::from("isolated-config"))).unwrap();
        assert_eq!(resolved, PathBuf::from("isolated-config/mk-studio-v2"));
    }
}
