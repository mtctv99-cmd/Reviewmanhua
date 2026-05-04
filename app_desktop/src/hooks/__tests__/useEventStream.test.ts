/**
 * Unit tests for useEventStream hook.
 */
import { renderHook, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";

import { useEventStream, type JobEvent } from "../useEventStream";

// Mock EventSource
class MockEventSource {
  static instances: MockEventSource[] = [];
  listeners: Record<string, ((event: MessageEvent) => void)[]> = {};
  url: string;

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, handler: (event: MessageEvent) => void) {
    if (!this.listeners[type]) {
      this.listeners[type] = [];
    }
    this.listeners[type].push(handler);
  }

  dispatchEvent(type: string, data: unknown) {
    const event = { data: JSON.stringify(data) } as MessageEvent;
    (this.listeners[type] || []).forEach((h) => h(event));
  }

  close() {}
}

vi.stubGlobal("EventSource", MockEventSource);

// Mock getBackendUrl
vi.mock("../../api/client", () => ({
  getBackendUrl: () => "http://localhost:8000",
}));

describe("useEventStream", () => {
  beforeEach(() => {
    MockEventSource.instances = [];
  });

  it("test_job_event_extended_fields — JobEvent type includes pipeline progress fields", () => {
    const event: JobEvent = {
      id: "job-1",
      type: "pipeline",
      status: "running",
      progress: 50,
      chunk_index: 2,
      chunk_state: "running",
      frame_indices: [10],
      attempt: 1,
      total_chunks: 5,
      completed_chunks: 2,
      failed_chunks: 0,
    };
    expect(event.chunk_index).toBe(2);
    expect(event.chunk_state).toBe("running");
    expect(event.frame_indices).toEqual([10]);
  });

  it("job.updated events are still captured", () => {
    const { result } = renderHook(() => useEventStream());

    const source = MockEventSource.instances[0];
    expect(source).toBeDefined();

    const jobEvent: JobEvent = {
      id: "job-123",
      type: "pipeline",
      status: "running",
      progress: 30,
    };

    act(() => {
      source.dispatchEvent("job.updated", jobEvent);
    });

    expect(result.current.events).toHaveLength(1);
    expect(result.current.events[0].id).toBe("job-123");
  });

  it("job.updated replaces the previous event with the same id", () => {
    const { result } = renderHook(() => useEventStream());

    const source = MockEventSource.instances[0];

    act(() => {
      source.dispatchEvent("job.updated", {
        id: "job-123",
        type: "pipeline.run-batch",
        status: "running",
        progress: 10,
        message: "frame 1/3",
      } satisfies JobEvent);
      source.dispatchEvent("job.updated", {
        id: "job-123",
        type: "pipeline.run-batch",
        status: "completed",
        progress: 100,
        message: "done",
      } satisfies JobEvent);
    });

    expect(result.current.events).toHaveLength(1);
    expect(result.current.events[0]).toMatchObject({
      id: "job-123",
      status: "completed",
      progress: 100,
      message: "done",
    });
  });

  it("pipeline.frame.updated dispatches a per-frame browser event", () => {
    const listener = vi.fn();
    window.addEventListener("mkstudio.pipeline.frame.updated", listener);
    renderHook(() => useEventStream());
    const source = MockEventSource.instances[0];

    act(() => {
      source.dispatchEvent("pipeline.frame.updated", {
        job_id: "job-123",
        job_type: "pipeline.run-batch",
        frame_result: {
          row_index: 1,
          text: "Frame realtime text",
        },
      });
    });

    expect(listener).toHaveBeenCalledTimes(1);
    expect(listener.mock.calls[0][0].detail.frame_result.text).toBe("Frame realtime text");
    window.removeEventListener("mkstudio.pipeline.frame.updated", listener);
  });

  it("job.updated prepends newer jobs and keeps recent history capped", () => {
    const { result } = renderHook(() => useEventStream());

    const source = MockEventSource.instances[0];

    act(() => {
      for (let index = 0; index < 22; index += 1) {
        source.dispatchEvent("job.updated", {
          id: `job-${index}`,
          type: "pipeline.run-frame",
          status: "running",
          progress: index,
        } satisfies JobEvent);
      }
    });

    expect(result.current.events).toHaveLength(20);
    expect(result.current.events[0]?.id).toBe("job-21");
    expect(result.current.events[19]?.id).toBe("job-2");
  });
});
