use crate::models::{CharacterMemory, StoryContext};
use std::sync::Mutex;

pub struct StoryBrainService {
    context: Mutex<StoryContext>,
}

impl StoryBrainService {
    pub fn new() -> Self {
        Self {
            context: Mutex::new(StoryContext::default()),
        }
    }

    pub fn get_context(&self) -> StoryContext {
        self.context.lock().unwrap().clone()
    }

    pub fn update_context(&self, ctx: StoryContext) {
        *self.context.lock().unwrap() = ctx;
    }

    pub fn update_summary(&self, new_summary: &str) {
        let mut guard = self.context.lock().unwrap();
        guard.summary_so_far = new_summary.to_string();
    }

    pub fn add_character(&self, char_mem: CharacterMemory) {
        let mut guard = self.context.lock().unwrap();
        guard.characters.retain(|c| c.name != char_mem.name);
        guard.characters.push(char_mem);
    }

    pub fn remove_character(&self, name: &str) {
        let mut guard = self.context.lock().unwrap();
        guard.characters.retain(|c| c.name != name);
    }

    pub fn get_character(&self, name: &str) -> Option<CharacterMemory> {
        let guard = self.context.lock().unwrap();
        guard.characters.iter().find(|c| c.name == name).cloned()
    }

    pub fn update_world_notes(&self, notes: &str) {
        let mut guard = self.context.lock().unwrap();
        guard.world_notes = notes.to_string();
    }

    pub fn set_chapter(&self, chapter: u32) {
        let mut guard = self.context.lock().unwrap();
        guard.current_chapter = chapter;
    }

    pub fn reset(&self) {
        *self.context.lock().unwrap() = StoryContext::default();
    }
}
