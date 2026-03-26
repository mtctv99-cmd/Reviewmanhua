import { useEffect, useState } from "react";

import { getBackendUrl } from "../api/client";

export type JobEvent = {
  id: string;
  type: string;
  status: string;
  progress: number;
  message?: string;
  error?: string;
  result?: unknown;
};

export function useEventStream() {
  const [events, setEvents] = useState<JobEvent[]>([]);

  useEffect(() => {
    const source = new EventSource(`${getBackendUrl()}/events/stream`);
    source.addEventListener("open", () => {
      console.log("event_stream_open");
    });
    source.addEventListener("job.updated", (event) => {
      const payload = JSON.parse((event as MessageEvent).data) as JobEvent;
      console.log("event_stream_job_updated", payload);
      setEvents((current) => {
        const next = current.filter((item) => item.id !== payload.id);
        return [payload, ...next].slice(0, 20);
      });
    });
    source.addEventListener("error", (event) => {
      console.error("event_stream_error", event);
    });
    return () => source.close();
  }, []);

  return events;
}
