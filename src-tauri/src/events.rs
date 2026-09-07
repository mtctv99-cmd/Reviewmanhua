use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::sync::Arc;
use tokio::sync::broadcast::{self, Receiver, Sender};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SseMessage {
    pub event: String,
    pub data: Value,
}

pub struct EventHub {
    sender: Sender<SseMessage>,
}

impl EventHub {
    pub fn new(capacity: usize) -> Self {
        let (sender, _) = broadcast::channel(capacity);
        Self { sender }
    }

    pub fn emit(&self, event: &str, data: Value) {
        let msg = SseMessage {
            event: event.to_string(),
            data,
        };
        // Bỏ qua lỗi nếu không có receiver nào đang lắng nghe
        let _ = self.sender.send(msg);
    }

    pub fn subscribe(&self) -> Receiver<SseMessage> {
        self.sender.subscribe()
    }
}

impl Default for EventHub {
    fn default() -> Self {
        Self::new(256)
    }
}

pub type SharedEventHub = Arc<EventHub>;

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn test_event_hub_broadcast_flow() {
        let hub = EventHub::new(16);
        let mut rx1 = hub.subscribe();
        let mut rx2 = hub.subscribe();

        hub.emit(
            "job.updated",
            serde_json::json!({ "id": "job_1", "status": "running" }),
        );

        let msg1 = rx1.recv().await.expect("rx1 should receive event");
        assert_eq!(msg1.event, "job.updated");
        assert_eq!(msg1.data["id"], "job_1");

        let msg2 = rx2.recv().await.expect("rx2 should receive event");
        assert_eq!(msg2.event, "job.updated");
        assert_eq!(msg2.data["status"], "running");
    }
}
