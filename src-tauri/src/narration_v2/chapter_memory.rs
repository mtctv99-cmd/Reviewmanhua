use super::*;

#[derive(Clone, Default, serde::Serialize, serde::Deserialize, PartialEq, Debug)]
struct Snapshot {
    memory: String,
    recent: Vec<String>,
}

#[derive(serde::Serialize, serde::Deserialize)]
struct Saved {
    predecessor: Option<String>,
    start: Snapshot,
    running: Snapshot,
    end: Option<Snapshot>,
    next: usize,
    prefix: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    completion_prefix: Option<String>,
    #[serde(default)]
    isolated_session: bool,
    #[serde(default)]
    session: SessionState,
}

#[derive(Clone, Default, serde::Serialize, serde::Deserialize)]
struct SessionState {
    base: Option<String>,
    accepted: Option<String>,
    pending: bool,
}

fn next_frame(last_frame: i64) -> Option<usize> {
    usize::try_from(last_frame).ok().and_then(|index| index.checked_add(1))
}

fn may_resume(first: usize, db_next: Option<usize>) -> bool {
    first > 0 && db_next == Some(first)
}

impl Saved {
    fn into_end(self, last_frame: i64) -> Snapshot {
        let next = next_frame(last_frame);
        self.end.filter(|_| next == Some(self.next)).unwrap_or_default()
    }

    fn matches(&self, first: usize, prefix: &str) -> bool {
        first > 0
            && self.next == first
            && self.prefix == prefix
    }
}

pub(super) struct Checkpoint {
    pub(super) dir: PathBuf,
    pub(super) running: String,
    pub(super) recent: Vec<String>,
    saved: Saved,
    prefix: Sha256,
    contiguous: bool,
    completed_repair: Option<CompletedRepair>,
}

struct CompletedRepair {
    checkpoint: Saved,
    changes: std::collections::HashMap<usize, String>,
}

fn scope(story: Option<&str>, project: &str) -> String {
    format!("{:x}", Sha256::digest(format!("chapter-v2:{story:?}:{project}")))
}

fn extend(prefix: &mut Sha256, index: usize, image: &str, narration: &str) {
    prefix.update((index as u64).to_le_bytes());
    for field in [image, narration.trim()] {
        prefix.update((field.len() as u64).to_le_bytes());
        prefix.update(field.as_bytes());
    }
}

fn read_saved(dir: &Path) -> Result<Option<Saved>> {
    match std::fs::read(dir.join("checkpoint.json")) {
        Ok(bytes) => Ok(Some(serde_json::from_slice(&bytes)?)),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error.into()),
    }
}

fn recoverable_saved(dir: &Path) -> Result<Option<Saved>> {
    match read_saved(dir) {
        Err(error) if error.downcast_ref::<serde_json::Error>().is_some() => Ok(None),
        result => result,
    }
}

fn context_scope(root: &Path, story: Option<&str>, project: &str, revision: u64, selected: Option<&str>) -> Result<(String, bool)> {
    let baseline = scope(story, project);
    if revision > 0 {
        return Ok((format!("{:x}", Sha256::digest(format!("{baseline}:context:{revision}"))), true));
    }
    // Older databases already recorded the selected ID but did not version
    // checkpoints. A pinned *different* predecessor proves an old selection.
    let previous = match story {
        Some(_) => recoverable_saved(&root.join(&baseline))?.and_then(|saved| saved.predecessor),
        None => None,
    };
    if previous.as_deref().is_some_and(|previous| Some(previous) != selected) {
        return Ok((format!("{:x}", Sha256::digest(format!("{baseline}:legacy-selection:{selected:?}"))), true));
    }
    Ok((baseline, false))
}

pub(super) fn pending_resume(project: &Project, story: Option<(&StoryDb, &str)>) -> Result<Option<usize>> {
    let root = crate::app_paths::app_data_dir()?.join("opencode-narra").join("chapters");
    pending_resume_at(&root, project, story)
}

fn pending_resume_at(root: &Path, project: &Project, story: Option<(&StoryDb, &str)>) -> Result<Option<usize>> {
    let (revision, predecessor) = if let Some((database, story_id)) = story {
        let revisions = database.narration_context_revisions(story_id)?;
        let profile = database.get_story_profile(story_id)?;
        let predecessor = profile.project_contexts.into_iter()
            .find(|row| row.project_id == project.project_id).and_then(|row| row.predecessor_project_id);
        (revisions.get(&project.project_id).copied().unwrap_or_default(), predecessor)
    } else {
        (0, None)
    };
    let (hash, _) = context_scope(root, story.map(|(_, id)| id), &project.project_id, revision, predecessor.as_deref())?;
    let Some(saved) = recoverable_saved(&root.join(hash))?.filter(|saved| saved.session.pending) else {
        return Ok(None);
    };
    let mut digest = Sha256::new();
    let mut count = 0;
    for (index, scene) in project.chapters.iter().flat_map(|chapter| &chapter.scenes)
        .take(saved.next).enumerate()
    {
        extend(&mut digest, index, &scene.image_path, &scene.narration_text);
        count += 1;
    }
    anyhow::ensure!(count == saved.next && saved.prefix == format!("{:x}", digest.finalize()),
        "Phần lời kể đã lưu khác với checkpoint OpenCode. Hãy chọn Chạy mới từ lời kể.");
    Ok(Some(saved.next))
}

fn is_complete(saved: Option<&Saved>, next: Option<usize>) -> bool {
    saved.is_some_and(|saved| saved.end.is_some() && next == Some(saved.next))
}

pub(super) fn requires_context_rewrite(project: &Project, database: &StoryDb, story_id: &str) -> Result<bool> {
    let root = crate::app_paths::app_data_dir()?.join("opencode-narra").join("chapters");
    requires_context_rewrite_at(&root, project, database, story_id)
}

fn requires_context_rewrite_at(root: &Path, project: &Project, database: &StoryDb, story_id: &str) -> Result<bool> {
    let contexts = database.get_story_profile(story_id)?.project_contexts;
    let Some(row) = contexts.iter().find(|row| row.project_id == project.project_id) else {
        return Ok(false);
    };
    let revisions = database.narration_context_revisions(story_id)?;
    let (hash, changed) = context_scope(root, Some(story_id), &project.project_id,
        revisions.get(&project.project_id).copied().unwrap_or_default(), row.predecessor_project_id.as_deref())?;
    if !changed {
        return Ok(false);
    }
    let saved = recoverable_saved(&root.join(hash))?;
    Ok(!is_complete(saved.as_ref(), next_frame(row.last_frame)))
}

fn completion_prefix<'a>(
    scenes: impl Iterator<Item = (usize, &'a str, &'a str)>,
) -> Option<String> {
    let mut digest = Sha256::new();
    for (index, image, narration) in scenes {
        if narration.trim().is_empty() {
            return None;
        }
        extend(&mut digest, index, image, narration);
    }
    Some(format!("{:x}", digest.finalize()))
}

impl Checkpoint {
    fn advance(&mut self, index: usize, image: &str, narration: &str) {
        self.contiguous &= index == self.saved.next && (self.saved.session.pending || !narration.trim().is_empty());
        extend(&mut self.prefix, index, image, narration);
        self.saved.running.push(narration);
        self.saved.next = index + 1;
    }

    fn finish_batch(&mut self, total: usize) {
        self.saved.end = (self.contiguous && self.saved.next == total).then(|| self.saved.running.clone());
        if self.saved.end.is_some() {
            self.saved.isolated_session = false;
        }
        if self.saved.next == total {
            self.saved.session.pending = false;
        }
    }

    pub(super) fn isolated_session(&self) -> bool {
        self.saved.isolated_session
    }

    pub(super) fn session(&self) -> Option<&str> {
        if self.saved.next == 0 {
            self.saved.session.base.as_deref()
        } else {
            self.saved.session.accepted.as_deref()
        }
    }

    pub(super) fn begin(&mut self) -> Result<()> {
        self.saved.session.pending = true;
        Self::write_saved(&self.dir, &self.saved)
    }

    fn write_saved(dir: &Path, saved: &Saved) -> Result<()> {
        let staging = dir.join("checkpoint.tmp");
        let mut file = std::fs::File::create(&staging)?;
        serde_json::to_writer(&mut file, saved)?;
        file.sync_all()?;
        drop(file);
        std::fs::rename(staging, dir.join("checkpoint.json"))?;
        Ok(())
    }

    pub(super) fn open(
        project: &Project,
        story: Option<(&StoryDb, &str)>,
        first: usize,
        repair_frames: Option<&[FrameRef]>,
    ) -> Result<Self> {
        let root = crate::app_paths::app_data_dir()?.join("opencode-narra").join("chapters");
        Self::open_at(&root, project, story, first, repair_frames)
    }

    fn open_at(
        root: &Path,
        project: &Project,
        story: Option<(&StoryDb, &str)>,
        first: usize,
        repair_frames: Option<&[FrameRef]>,
    ) -> Result<Self> {
        let (contexts, revisions) = if let Some((database, id)) = story {
            database.ensure_project_lineage(id, &project.project_id)?;
            (database.get_story_profile(id)?.project_contexts, database.narration_context_revisions(id)?)
        } else {
            (Vec::new(), Default::default())
        };
        let current = contexts.iter().find(|row| row.project_id == project.project_id);
        let selected_predecessor = current.and_then(|row| row.predecessor_project_id.clone());
        let (workspace_hash, changed) = context_scope(root, story.map(|(_, id)| id), &project.project_id,
            revisions.get(&project.project_id).copied().unwrap_or_default(), selected_predecessor.as_deref())?;
        let dir = root.join(&workspace_hash);
        let own = recoverable_saved(&dir)?;
        if repair_frames.is_some() {
            anyhow::ensure!(
                !own.as_ref().is_some_and(|saved| saved.session.pending),
                "Chương này có lượt tạo lời đang dở. Hãy chọn Chạy tiếp hoặc Chạy mới từ lời kể trước khi thử lại từng khung."
            );
        }
        // Carry an interrupted historical rewrite across jobs. Revision
        // changes use a new checkpoint directory and establish a new timeline.
        let isolated_session = own.as_ref().is_some_and(|saved| {
            saved.isolated_session || (first == 0 && repair_frames.is_none() && !saved.session.pending)
        });
        let resume_at = if story.is_some() { current.and_then(|row| next_frame(row.last_frame)) } else { Some(first) };
        let rewrite_required = changed && !is_complete(own.as_ref(), resume_at);
        std::fs::create_dir_all(&dir)?;
        // A saved start belongs to this revision. Switching lineage retires
        // the old workspace without modifying its snapshots.
        let mut predecessor = own.as_ref().and_then(|saved| saved.predecessor.clone());
        let mut start = own.as_ref().map(|saved| saved.start.clone()).unwrap_or_default();
        let mut session = own.as_ref().map(|saved| saved.session.clone()).unwrap_or_default();
        if let Some((_, story_id)) = story {
            if own.is_none() && first == 0 {
                if let Some(previous) = selected_predecessor.as_deref() {
                    if let Some(row) = contexts.iter().find(|row| row.project_id == previous) {
                        let (hash, _) = context_scope(root, Some(story_id), previous,
                            revisions.get(previous).copied().unwrap_or_default(), row.predecessor_project_id.as_deref())?;
                        let prior_dir = root.join(hash);
                        if let Ok(Some(saved)) = read_saved(&prior_dir) {
                            if saved.end.is_some() && next_frame(row.last_frame) == Some(saved.next) {
                                predecessor = Some(previous.to_owned());
                                session.base = saved.session.accepted.clone();
                                start = saved.into_end(row.last_frame);
                            }
                        }
                    }
                    anyhow::ensure!(!changed || predecessor.is_some(),
                        "Chương tiền nhiệm chưa có bộ nhớ cuối chương hợp lệ. Hãy hoàn tất lời kể của chương đó trước.");
                }
            }
        }
        let mut prefix = Sha256::new();
        let mut running = start.clone();
        let mut contiguous = true;
        for (index, scene) in project.chapters.iter().flat_map(|chapter| &chapter.scenes).take(first).enumerate() {
            contiguous &= crate::jobs::narration_ready(scene);
            extend(&mut prefix, index, &scene.image_path, &scene.narration_text);
            running.push(&scene.narration_text);
        }
        let digest = format!("{:x}", prefix.clone().finalize());
        let managed_resume = repair_frames.is_none() && own.as_ref().is_some_and(|saved| {
            saved.session.pending && saved.matches(first, &digest)
        });
        anyhow::ensure!(!rewrite_required || ((first == 0 || managed_resume) && repair_frames.is_none()),
            "{CONTEXT_REWRITE_REQUIRED}");
        if managed_resume || may_resume(first, resume_at) {
            if let Some(saved) = own.as_ref().filter(|saved| saved.matches(first, &digest)) {
                running = saved.running.clone();
            }
        }
        if managed_resume {
            // A validated empty response is allowed. The entire preceding
            // range was already accepted and its prefix has just matched.
            contiguous = true;
        } else {
            session.accepted = None;
            session.pending = false;
        }
        let completed_repair = own.and_then(|checkpoint| {
            let targets = repair_frames?;
            let total: usize = project.chapters.iter().map(|chapter| chapter.scenes.len()).sum();
            if story.is_none() || targets.is_empty() || targets.len() >= total
                || targets.iter().any(|frame| frame.index >= total)
                || resume_at != Some(total) || checkpoint.next != total || checkpoint.end.is_none()
                // A blank start can have a selected predecessor whose ending
                // was unavailable. An actual reparent resets the DB cursor.
                || (checkpoint.predecessor.is_some() && checkpoint.predecessor != selected_predecessor)
            {
                return None;
            }
            let current_prefix = completion_prefix(project.chapters.iter().flat_map(|chapter| &chapter.scenes)
                .enumerate().map(|(index, scene)| (index, scene.image_path.as_str(), scene.narration_text.as_str())))?;
            if current_prefix != checkpoint.completion_prefix.as_deref().unwrap_or(&checkpoint.prefix) {
                return None;
            }
            Some(CompletedRepair { checkpoint, changes: Default::default() })
        });
        Ok(Self {
            dir, prefix, contiguous, running: running.memory.clone(), recent: running.recent.clone(),
            saved: Saved { predecessor, start, running, end: None, next: first, prefix: digest, completion_prefix: None, isolated_session, session },
            completed_repair,
        })
    }

    #[cfg(test)]
    pub(super) fn save(&mut self, project: &Project, story: Option<(&StoryDb, &str)>, frames: &[FrameRef], results: &[FrameResult], update: Option<&str>) -> Result<()> {
        self.save_with_session(project, story, frames, results, update, None)
    }

    pub(super) fn save_with_session(&mut self, project: &Project, story: Option<(&StoryDb, &str)>, frames: &[FrameRef], results: &[FrameResult], update: Option<&str>, session: Option<&str>) -> Result<()> {
        if let Some(session) = session {
            self.saved.session.accepted = Some(session.to_owned());
        }
        let scenes: Vec<_> = project.chapters.iter().flat_map(|chapter| &chapter.scenes).collect();
        for (frame, result) in frames.iter().zip(results) {
            let scene = scenes.get(frame.index).ok_or_else(|| anyhow::anyhow!("Frame ngoài phạm vi dự án: {}", frame.index))?;
            self.advance(frame.index, &scene.image_path, &result.narration_text);
            if let Some(repair) = &mut self.completed_repair {
                repair.changes.insert(frame.index, result.narration_text.clone());
            }
        }
        if let Some(memory) = update.map(str::trim).filter(|value| !value.is_empty()) {
            self.saved.running.memory = memory.to_owned();
        }
        self.running.clone_from(&self.saved.running.memory);
        self.recent.clone_from(&self.saved.running.recent);
        self.saved.prefix = format!("{:x}", self.prefix.clone().finalize());
        let managed = self.saved.session.pending;
        self.finish_batch(scenes.len());
        let database_scope = story.filter(|_| self.completed_repair.is_none());
        let saved = if let Some(repair) = &mut self.completed_repair {
            // Keep the verified ending and database cursor. Track changes to
            // the chapter separately from the running checkpoint's prefix.
            repair.checkpoint.completion_prefix = completion_prefix(scenes.iter().enumerate().map(|(index, scene)| {
                let narration = repair.changes.get(&index).unwrap_or(&scene.narration_text);
                (index, scene.image_path.as_str(), narration.as_str())
            }));
            if repair.checkpoint.completion_prefix.is_none() {
                anyhow::bail!("Không thể giữ bộ nhớ cuối chương khi có lời kể trống");
            }
            &repair.checkpoint
        } else {
            &self.saved
        };
        let save_progress = |(database, story_id): (&StoryDb, &str)| {
            database.save_project_context(
                story_id, &project.project_id, &self.running, &self.saved.running.recent, self.saved.next - 1,
            )
        };
        // A completed JSON is selectable as a predecessor only once SQLite
        // has the same cursor. Commit SQLite first for this final publication.
        // If interrupted, the prior pending JSON still permits exact resume
        // even though SQLite is ahead.
        if managed && saved.end.is_some() {
            if let Some(scope) = database_scope {
                save_progress(scope)?;
            }
            Self::write_saved(&self.dir, saved)?;
        } else {
            Self::write_saved(&self.dir, saved)?;
            if let Some(scope) = database_scope {
                save_progress(scope)?;
            }
        }
        Ok(())
    }
}

impl Snapshot {
    fn push(&mut self, text: &str) {
        if !text.trim().is_empty() {
            self.recent.push(text.trim().to_owned());
            self.recent.drain(..self.recent.len().saturating_sub(6));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Fixture {
        root: PathBuf,
        database: StoryDb,
        story_id: String,
    }

    impl Fixture {
        fn new() -> Self {
            let database = StoryDb::new(Path::new(":memory:")).unwrap();
            let story_id = database.create_story("checkpoint regression").unwrap().id;
            Self {
                root: std::env::temp_dir().join(format!("chapter-memory-test-{}", uuid::Uuid::new_v4())),
                database,
                story_id,
            }
        }

        fn context(&self, project: &str, memory: &str, last_frame: usize) {
            self.database.save_project_context(&self.story_id, project, memory, &[memory.to_owned()], last_frame).unwrap();
        }

        fn select(&self, project: &str, predecessor: &str) {
            self.database.set_project_predecessor(&self.story_id, project, Some(predecessor)).unwrap();
        }

        fn write(&self, project: &str, saved: &Saved) {
            let dir = self.root.join(scope(Some(&self.story_id), project));
            std::fs::create_dir_all(&dir).unwrap();
            std::fs::write(dir.join("checkpoint.json"), serde_json::to_vec(saved).unwrap()).unwrap();
        }

        fn open(&self, project: &Project, first: usize) -> Checkpoint {
            self.try_open(project, first).unwrap()
        }

        fn try_open(&self, project: &Project, first: usize) -> Result<Checkpoint> {
            Checkpoint::open_at(&self.root, project, Some((&self.database, &self.story_id)), first, None)
        }

        fn requires_rewrite(&self, project: &Project) -> bool {
            requires_context_rewrite_at(&self.root, project, &self.database, &self.story_id).unwrap()
        }

        fn completed_predecessor(&self, project: &str, memory: &str) {
            self.context(project, memory, 0);
            let mut prior = checkpoint(0, true);
            prior.advance(0, "prior.jpg", memory);
            prior.saved.running.memory = memory.into();
            prior.saved.prefix = format!("{:x}", prior.prefix.clone().finalize());
            prior.finish_batch(1);
            self.write(project, &prior.saved);
        }

        fn save_first_frame(&self, project: &Project, state: &mut Checkpoint, memory: &str) {
            let scene = &project.chapters[0].scenes[0];
            let frame = FrameRef { index: 0, image_path: scene.image_path.clone() };
            let result = FrameResult { narration_text: scene.narration_text.clone(), ..Default::default() };
            state.save(project, Some((&self.database, &self.story_id)), &[frame], &[result], Some(memory)).unwrap();
        }
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            if self.root.exists() {
                std::fs::remove_dir_all(&self.root).unwrap();
            }
        }
    }

    fn project_with_prefix() -> Project {
        let mut project = Project::default();
        project.project_id = "current".into();
        let mut chapter = crate::models::Chapter::default();
        let mut scene = crate::models::Scene::default();
        scene.image_path = "images/1.jpg".into();
        scene.narration_text = "prefix narration".into();
        chapter.scenes.push(scene);
        project.chapters.push(chapter);
        project
    }

    #[test]
    fn rewrite_preserves_own_start_until_predecessor_selection_changes() {
        let fixture = Fixture::new();
        let project = project_with_prefix();
        fixture.completed_predecessor("prior", "original predecessor");
        fixture.completed_predecessor("other", "other predecessor");
        fixture.select(&project.project_id, "prior");
        let mut original = fixture.open(&project, 0);
        let expected = original.saved.start.clone();
        assert_eq!(expected.memory, "original predecessor");
        fixture.save_first_frame(&project, &mut original, "current chapter later memory");
        fixture.completed_predecessor("prior", "changed predecessor");
        assert_eq!(fixture.open(&project, 0).saved.start, expected);
        assert!(!fixture.requires_rewrite(&project));

        fixture.select(&project.project_id, "other");
        assert!(fixture.requires_rewrite(&project));
        assert!(fixture.try_open(&project, 1).is_err());
        let mut changed = fixture.open(&project, 0);
        assert_eq!(changed.saved.start.memory, "other predecessor");
        assert_eq!(changed.saved.predecessor.as_deref(), Some("other"));
        assert_ne!(changed.dir, original.dir);
        assert_eq!(read_saved(&original.dir).unwrap().unwrap().start, expected);
        fixture.save_first_frame(&project, &mut changed, "current chapter under other predecessor");
        assert!(!fixture.requires_rewrite(&project));
        assert_eq!(fixture.open(&project, 1).running, "current chapter under other predecessor");
    }

    #[test]
    fn legacy_checkpoint_with_a_different_pinned_parent_uses_selected_lineage() {
        let fixture = Fixture::new();
        let project = project_with_prefix();
        fixture.completed_predecessor("new", "new predecessor");
        fixture.select(&project.project_id, "new");
        let mut legacy = checkpoint(1, true);
        legacy.saved.predecessor = Some("old".into());
        legacy.saved.start.memory = "old memory".into();
        fixture.write(&project.project_id, &legacy.saved);
        assert!(fixture.requires_rewrite(&project));

        let mut rewritten = fixture.open(&project, 0);
        assert_eq!(rewritten.running, "new predecessor");
        fixture.save_first_frame(&project, &mut rewritten, "updated memory");
        assert!(!fixture.requires_rewrite(&project));
        assert_eq!(fixture.open(&project, 1).running, "updated memory");
        assert!(read_saved(&fixture.root.join(scope(Some(&fixture.story_id), &project.project_id))).unwrap().is_some());
    }

    #[test]
    fn fresh_requires_valid_completion_checkpoint_for_predecessor() {
        let fixture = Fixture::new();
        let project = project_with_prefix();
        fixture.context("prior", "legacy frame zero", 0);
        fixture.context("other", "selected predecessor", 2);
        fixture.select(&project.project_id, "prior");
    let opened = fixture.open(&project, 0);
    assert_eq!(opened.saved.start, Snapshot::default());
    assert_eq!(opened.saved.predecessor, None);
        fixture.select(&project.project_id, "other");
        assert!(fixture.try_open(&project, 0).is_err());
        let mut prior = checkpoint(3, true);
        prior.saved.running.memory = "verified end".into();
        prior.saved.end = Some(prior.saved.running.clone());
        fixture.write("other", &prior.saved);
    let opened = fixture.open(&project, 0);
    assert_eq!(opened.running, "verified end");
    assert_eq!(opened.saved.predecessor.as_deref(), Some("other"));
        prior.saved.end = None;
        fixture.write("other", &prior.saved);
        assert!(fixture.try_open(&project, 0).is_err());
        prior.saved.end = Some(prior.saved.running.clone());
        prior.saved.next = 4;
        fixture.write("other", &prior.saved);
        assert!(fixture.try_open(&project, 0).is_err());
    }

    #[test]
    fn middle_frame_retry_keeps_verified_checkpoint_for_successor() {
        check_middle_frame_retry_keeps_verified_checkpoint(false);
    }

    #[test]
    fn middle_frame_retry_keeps_verified_checkpoint_after_blank_linked_start() {
        check_middle_frame_retry_keeps_verified_checkpoint(true);
    }

    fn check_middle_frame_retry_keeps_verified_checkpoint(link_unavailable_predecessor: bool) {
        let fixture = Fixture::new();
        let story = Some((&fixture.database, fixture.story_id.as_str()));
        let mut project = project_with_prefix();
        if link_unavailable_predecessor {
            fixture.context("prior", "legacy predecessor without checkpoint", 0);
            fixture.select(&project.project_id, "prior");
        }
        for i in 2..=3 {
            project.chapters[0].scenes.push(crate::models::Scene {
                image_path: format!("images/{i}.jpg"),
                narration_text: format!("Frame {i}"),
                ..Default::default()
            });
        }
        let frames: Vec<_> = project.chapters[0].scenes.iter().enumerate().map(|(index, scene)| {
            FrameRef { index, image_path: scene.image_path.clone() }
        }).collect();
        let results: Vec<_> = project.chapters[0].scenes.iter().map(|scene| FrameResult {
            narration_text: scene.narration_text.clone(),
            ..Default::default()
        }).collect();
        let mut initial = fixture.open(&project, 0);
        assert_eq!(initial.saved.start, Snapshot::default());
        assert_eq!(initial.saved.predecessor, None);
        initial.save(&project, story, &frames, &results, Some("verified chapter end")).unwrap();
        let mut successor = project_with_prefix();
        successor.project_id = "successor".into();
        fixture.select(&successor.project_id, &project.project_id);
        assert_eq!(fixture.open(&successor, 0).running, "verified chapter end");

        let repaired = FrameResult { narration_text: "Repaired frame 2".into(), ..Default::default() };
        let mut retry = Checkpoint::open_at(&fixture.root, &project, story, 1, Some(&frames[1..2])).unwrap();
        retry.save(&project, story, &frames[1..2], &[repaired], Some("retry-only context")).unwrap();

        assert_eq!(fixture.open(&successor, 0).running, "verified chapter end");
        // The callback commits this edit to the project before saving the checkpoint.
        project.chapters[0].scenes[1].narration_text = "Repaired frame 2".into();
        let mut second_retry = Checkpoint::open_at(&fixture.root, &project, story, 1, Some(&frames[1..2])).unwrap();
        let repaired_again = FrameResult { narration_text: "Another frame 2 edit".into(), ..Default::default() };
        second_retry.save(&project, story, &frames[1..2], &[repaired_again], Some("second retry context")).unwrap();
        assert_eq!(fixture.open(&successor, 0).running, "verified chapter end");
        let context = fixture.database.get_story_profile(&fixture.story_id).unwrap().project_contexts
            .into_iter().find(|row| row.project_id == project.project_id).unwrap();
        assert_eq!(context.last_frame, 2);

        project.chapters[0].scenes[1].narration_text = "Another frame 2 edit".into();
        let mut externally_edited = project.clone();
        externally_edited.chapters[0].scenes[0].narration_text = "Unverified edit".into();
        let stale = Checkpoint::open_at(&fixture.root, &externally_edited, story, 1, Some(&frames[1..2])).unwrap();
        assert!(stale.completed_repair.is_none());

        let continued = fixture.open(&project, frames.len());
        assert!(continued.running.is_empty());
        assert!(continued.recent.iter().any(|line| line == "Another frame 2 edit"));

        if link_unavailable_predecessor {
            fixture.completed_predecessor("other", "different predecessor");
            fixture.select(&project.project_id, "other");
            assert!(Checkpoint::open_at(&fixture.root, &project, story, 1, Some(&frames[1..2])).is_err());
            assert!(fixture.requires_rewrite(&successor));
            assert!(fixture.try_open(&successor, 0).is_err());
            let mut rewritten = fixture.open(&project, 0);
            rewritten.save(&project, story, &frames, &results, Some("reparented chapter end")).unwrap();
            assert_eq!(fixture.open(&successor, 0).running, "reparented chapter end");
            return;
        }

        // A full rewrite uses its own checkpoint and cannot inherit its old ending.
        let mut rewrite = fixture.open(&project, 0);
        rewrite.save(&project, story, &frames[..1], &results[..1], Some("new first frame context")).unwrap();
        assert_eq!(fixture.open(&successor, 0).running, "");
    }

    #[test]
    fn resume_uses_verified_running_or_reconstructs_prefix() {
        let fixture = Fixture::new();
        let mut project = project_with_prefix();
        let original = saved_resume(&fixture, &project);
        assert_eq!(fixture.open(&project, 1).running, "saved running memory");
        project.chapters[0].scenes[0].narration_text = "edited prefix".into();
        let edited = fixture.open(&project, 1);
        assert_eq!(edited.running, "predecessor");
        assert_eq!(edited.saved.running.recent.last().unwrap(), "edited prefix");
        project.chapters[0].scenes[0].narration_text = "prefix narration".into();
        fixture.context(&project.project_id, "different database progress", 1);
        assert_eq!(fixture.open(&project, 1).running, "predecessor");
        fixture.context(&project.project_id, "database progress", 0);
        fixture.completed_predecessor("prior", "changed predecessor");
        let resumed = fixture.open(&project, 1);
        assert_eq!(resumed.running, "saved running memory");
        assert_eq!(resumed.saved.start, original.start);
        assert_eq!(resumed.saved.predecessor, original.predecessor);
        assert_eq!(resumed.saved.running.recent.last().unwrap(), "prefix narration");
    }

    fn saved_resume(fixture: &Fixture, project: &Project) -> Saved {
        fixture.completed_predecessor("prior", "predecessor");
        fixture.select(&project.project_id, "prior");
        let mut original = fixture.open(project, 0);
        fixture.save_first_frame(project, &mut original, "saved running memory");
        original.saved
    }

    #[test]
    fn resume_preserves_start_after_predecessor_migrates_to_v2() {
        let fixture = Fixture::new();
        let mut project = project_with_prefix();
        fixture.context("prior", "predecessor", 0);
        fixture.select(&project.project_id, "prior");
        // Simulate a chapter that already pinned its start before its
        // predecessor wrote a v2 completion checkpoint.
        let mut legacy = fixture.open(&project, 0);
        legacy.saved.predecessor = Some("prior".into());
        legacy.saved.start.memory = "predecessor".into();
        legacy.saved.running = legacy.saved.start.clone();
        fixture.save_first_frame(&project, &mut legacy, "saved running memory");
        let original = legacy.saved;
        fixture.completed_predecessor("prior", "new end");
        let resumed = fixture.open(&project, 1);
        assert_eq!(resumed.saved.start, original.start);
        assert_eq!(resumed.saved.predecessor, original.predecessor);
        assert_eq!(resumed.running, "saved running memory");
        project.chapters[0].scenes[0].narration_text = "edited prefix".into();
        let rebuilt = fixture.open(&project, 1);
        assert_eq!(rebuilt.saved.start, original.start);
        assert_eq!(rebuilt.saved.predecessor, original.predecessor);
        assert_eq!(rebuilt.running, "predecessor");
        assert_eq!(rebuilt.recent.last().unwrap(), "edited prefix");
    }

    #[test]
    fn independent_selection_requires_frame_zero_and_uses_blank_start() {
        let fixture = Fixture::new();
        let project = project_with_prefix();
        saved_resume(&fixture, &project);
        fixture.database.set_project_predecessor(&fixture.story_id, &project.project_id, None).unwrap();
        assert!(fixture.requires_rewrite(&project));
        assert!(fixture.try_open(&project, 1).is_err());
        let mut cleared = fixture.open(&project, 0);
        assert_eq!(cleared.saved.start, Snapshot::default());
        assert!(cleared.running.is_empty());
        assert!(cleared.recent.is_empty());
        assert_eq!(cleared.saved.predecessor, None);
        fixture.save_first_frame(&project, &mut cleared, "independent memory");
        assert!(!fixture.requires_rewrite(&project));
        assert_eq!(fixture.open(&project, 1).running, "independent memory");
    }

    #[test]
    fn resume_ignores_corrupt_predecessor_checkpoint() {
        let fixture = Fixture::new();
        let mut project = project_with_prefix();
        let original = saved_resume(&fixture, &project);
        let prior_dir = fixture.root.join(scope(Some(&fixture.story_id), "prior"));
        std::fs::create_dir_all(&prior_dir).unwrap();
        std::fs::write(prior_dir.join("checkpoint.json"), "invalid json").unwrap();
        let resumed = fixture.open(&project, 1);
        assert_eq!(resumed.saved.start, original.start);
        assert_eq!(resumed.saved.predecessor, original.predecessor);
        assert_eq!(resumed.running, "saved running memory");
        project.chapters[0].scenes[0].narration_text = "edited prefix".into();
        let rebuilt = fixture.open(&project, 1);
        assert_eq!(rebuilt.saved.start, original.start);
        assert_eq!(rebuilt.saved.predecessor, original.predecessor);
        assert_eq!(rebuilt.running, "predecessor");
        assert_eq!(rebuilt.recent.last().unwrap(), "edited prefix");
    }

    #[test]
    fn rewrite_without_story_preserves_own_start() {
        let fixture = Fixture::new();
        let project = project_with_prefix();
        let dir = fixture.root.join(scope(None, &project.project_id));
        std::fs::create_dir_all(&dir).unwrap();
        let mut original = checkpoint(1, true);
        original.saved.start.memory = "original start".into();
        original.saved.start.recent = vec!["original recent".into()];
        original.saved.running.memory = "later running".into();
        std::fs::write(dir.join("checkpoint.json"), serde_json::to_vec(&original.saved).unwrap()).unwrap();
        let rewritten = Checkpoint::open_at(&fixture.root, &project, None, 0, None).unwrap();
        assert_eq!(rewritten.saved.running, original.saved.start);
    }

    fn checkpoint(next: usize, contiguous: bool) -> Checkpoint {
        Checkpoint {
            dir: PathBuf::new(),
            running: String::new(),
            recent: Vec::new(),
            saved: Saved {
                predecessor: None,
                start: Snapshot::default(),
                running: Snapshot::default(),
                end: None,
                next,
                prefix: String::new(),
                completion_prefix: None,
                isolated_session: false,
                session: SessionState::default(),
            },
            prefix: Sha256::new(),
            contiguous,
            completed_repair: None,
        }
    }

    #[test]
    fn interrupted_historical_rewrite_keeps_story_session_isolated_until_complete() {
        let fixture = Fixture::new();
        let mut project = project_with_prefix();
        let mut second = project.chapters[0].scenes[0].clone();
        second.image_path = "second.jpg".into();
        second.narration_text = "second".into();
        project.chapters[0].scenes.push(second.clone());

        let mut original = fixture.open(&project, 0);
        assert!(!original.isolated_session());
        fixture.save_first_frame(&project, &mut original, "original notes");
        let mut rewrite = fixture.open(&project, 0);
        assert!(rewrite.isolated_session());
        fixture.save_first_frame(&project, &mut rewrite, "rewritten notes");

        let mut resumed = fixture.open(&project, 1);
        assert!(resumed.isolated_session());
        let frame = FrameRef { index: 1, image_path: second.image_path };
        let result = FrameResult { narration_text: second.narration_text, ..Default::default() };
        resumed.save(
            &project, Some((&fixture.database, &fixture.story_id)), &[frame], &[result], None
        ).unwrap();
        assert!(!fixture.open(&project, 2).isolated_session());
    }

    #[test]
    fn reopened_project_requires_matching_database_progress() {
        assert!(!may_resume(12, next_frame(-1)));
        assert!(!may_resume(12, None));
        assert!(!may_resume(12, next_frame(5)));
        assert!(!may_resume(0, Some(0)));
        assert!(may_resume(12, next_frame(11)));
    }

    #[test]
    fn rewind_rejects_future_end() {
        let mut state = checkpoint(2, true);
        state.advance(2, "images/3.jpg", "Đoạn kết");
        state.finish_batch(3);
        assert!(state.saved.end.is_some());
        assert_eq!(state.saved.into_end(1), Snapshot::default());
    }

    #[test]
    fn sparse_batches_cannot_publish_end() {
        let mut state = checkpoint(0, true);
        state.advance(0, "images/1.jpg", "Đầu");
        state.advance(2, "images/3.jpg", "Giữa");
        state.finish_batch(4);
        state.advance(3, "images/4.jpg", "Cuối");
        state.finish_batch(4);
        assert!(state.saved.end.is_none());
    }

    #[test]
    fn last_frame_requires_complete_prefix() {
        for complete in [false, true] {
            let mut state = checkpoint(2, complete);
            state.advance(2, "images/3.jpg", "Cuối");
            state.finish_batch(3);
            assert_eq!(state.saved.end.is_some(), complete);
            assert_eq!(state.saved.into_end(2) != Snapshot::default(), complete);
        }
    }

    #[test]
    fn managed_resume_uses_last_accepted_grid_but_restart_branches_from_predecessor() {
        let fixture = Fixture::new();
        let story = Some((&fixture.database, fixture.story_id.as_str()));
        fixture.completed_predecessor("prior", "prior ending");
        let prior_dir = fixture.root.join(scope(Some(&fixture.story_id), "prior"));
        let mut prior = read_saved(&prior_dir).unwrap().unwrap();
        prior.session.accepted = Some("prior-completed-session".into());
        fixture.write("prior", &prior);

        let mut project = project_with_prefix();
        project.chapters[0].scenes = (0..13).map(|index| crate::models::Scene {
            image_path: format!("frame-{index}.jpg"),
            narration_text: format!("old text {index}"),
            ..Default::default()
        }).collect();
        fixture.select(&project.project_id, "prior");
        let mut initial = fixture.open(&project, 0);
        assert_eq!(initial.session(), Some("prior-completed-session"));
        initial.begin().unwrap();
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), Some(0));
        assert!(!fixture.open(&project, 0).isolated_session());

        let frames = (0..12).map(|index| FrameRef {
            index, image_path: project.chapters[0].scenes[index].image_path.clone(),
        }).collect::<Vec<_>>();
        let results = frames.iter().map(|frame| FrameResult {
            narration_text: if frame.index == 4 { String::new() } else { format!("new text {}", frame.index) },
            ..Default::default()
        }).collect::<Vec<_>>();
        for (frame, result) in frames.iter().zip(&results) {
            project.chapters[0].scenes[frame.index].narration_text.clone_from(&result.narration_text);
        }
        initial.save_with_session(&project, story, &frames, &results, Some("first grid"),
            Some("current-accepted-grid")).unwrap();

        // The next frame's old output can still be present, or its new output
        // can have reached .mk just before a crash; neither advances the cursor.
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), Some(12));
        project.chapters[0].scenes[12].narration_text = "new output committed before checkpoint".into();
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), Some(12));
        assert!(Checkpoint::open_at(&fixture.root, &project, story, 0, Some(&frames[..1])).is_err());
        let resumed = fixture.open(&project, 12);
        assert_eq!(resumed.session(), Some("current-accepted-grid"));
        assert_eq!(resumed.running, "first grid");
        let mut restarted = fixture.open(&project, 0);
        assert_eq!(restarted.session(), Some("prior-completed-session"));
        assert_eq!(restarted.running, "prior ending");
        restarted.begin().unwrap();
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), Some(0));
        assert_eq!(fixture.open(&project, 0).session(), Some("prior-completed-session"));

        let original = project.chapters[0].scenes[0].narration_text.clone();
        project.chapters[0].scenes[0].narration_text = "changed prefix".into();
        Checkpoint::write_saved(&initial.dir, &initial.saved).unwrap();
        assert!(pending_resume_at(&fixture.root, &project, story).is_err());
        project.chapters[0].scenes[0].narration_text = original;
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), Some(12));
        let mut wrong_project = project.clone();
        wrong_project.project_id = "unrelated".into();
        assert_eq!(pending_resume_at(&fixture.root, &wrong_project, story).unwrap(), None);
        fixture.database.set_project_predecessor(&fixture.story_id, &project.project_id, None).unwrap();
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), None);
        assert_eq!(fixture.open(&project, 0).session(), None);
    }

    #[test]
    fn sqlite_ahead_of_final_checkpoint_retries_grid_and_cannot_seed_successor() {
        let fixture = Fixture::new();
        let story = Some((&fixture.database, fixture.story_id.as_str()));
        let mut project = project_with_prefix();
        project.chapters[0].scenes.push(crate::models::Scene {
            image_path: "images/2.jpg".into(),
            narration_text: "Previously committed final frame".into(),
            ..Default::default()
        });
        let mut successor = project_with_prefix();
        successor.project_id = "successor".into();

        let mut first = fixture.open(&project, 0);
        first.begin().unwrap();
        let frame = FrameRef { index: 0, image_path: project.chapters[0].scenes[0].image_path.clone() };
        let result = FrameResult { narration_text: "prefix narration".into(), ..Default::default() };
        first.save_with_session(&project, story, &[frame], &[result], Some("first grid"), Some("first-session")).unwrap();

        // Simulate closing after the final .mk/SQLite writes, before publishing
        // the final JSON. Neither SQLite nor .mk may advance the accepted ID.
        fixture.select(&successor.project_id, &project.project_id);
        fixture.context(&project.project_id, "incomplete final publication", 1);
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), Some(1));
        match fixture.try_open(&successor, 0) {
            Ok(checkpoint) => assert!(checkpoint.session().is_none()),
            Err(error) => assert!(error.to_string().contains("tiền nhiệm")),
        }
        let mut resumed = fixture.open(&project, 1);
        assert_eq!(resumed.session(), Some("first-session"));
        resumed.begin().unwrap();
        let frame = FrameRef { index: 1, image_path: project.chapters[0].scenes[1].image_path.clone() };
        let result = FrameResult {
            narration_text: project.chapters[0].scenes[1].narration_text.clone(),
            ..Default::default()
        };
        resumed.save_with_session(&project, story, &[frame], &[result], Some("complete ending"), Some("final-session")).unwrap();
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), None);
        assert_eq!(fixture.open(&successor, 0).session(), Some("final-session"));

        // Reparenting also versions the checkpoint, so a stale pending
        // cursor cannot be reused even when it was otherwise valid.
        let mut rewrite = fixture.open(&project, 0);
        rewrite.begin().unwrap();
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), Some(0));
        fixture.completed_predecessor("new-prior", "new parent ending");
        fixture.select(&project.project_id, "new-prior");
        assert_eq!(pending_resume_at(&fixture.root, &project, story).unwrap(), None);
    }

    #[test]
    fn separates_projects_and_stories() {
        assert_ne!(scope(Some("story"), "one"), scope(Some("story"), "two"));
        assert_ne!(scope(Some("story"), "one"), scope(None, "one"));
        assert_ne!(scope(Some("a"), "bc"), scope(Some("ab"), "c"));
    }

    #[test]
    fn resume_requires_exact_prefix_and_cursor() {
        let start = Snapshot::default();
        let saved = Saved {
            predecessor: Some("prior".into()),
            start: start.clone(),
            running: Snapshot { memory: "later".into(), recent: vec![] },
            end: None,
            next: 3,
            prefix: "verified".into(),
            completion_prefix: None,
            isolated_session: false,
            session: SessionState::default(),
        };
        assert!(saved.matches(3, "verified"));
        assert!(!saved.matches(0, "verified"));
        assert!(!saved.matches(2, "verified"));
        assert!(!saved.matches(3, "edited"));
    }
}
