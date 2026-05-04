/**
 * Debounce utilities for optimizing frequent operations
 * Especially useful for autosave, API calls, and event handlers
 */

type UnknownFunction = (...args: any[]) => any;
type TimerHandle = ReturnType<typeof setTimeout>;

/**
 * Simple debounce - delays execution until no new calls received
 */
export function debounce<T extends UnknownFunction>(
  fn: T,
  delayMs: number
): (...args: Parameters<T>) => void {
  let timeoutId: TimerHandle | null = null;

  return (...args: Parameters<T>) => {
    if (timeoutId !== null) {
      clearTimeout(timeoutId);
    }
    timeoutId = setTimeout(() => {
      fn(...args);
      timeoutId = null;
    }, delayMs);
  };
}

/**
 * Async debounce - delays execution and returns promise
 */
export function debounceAsync<T extends UnknownFunction>(
  fn: T,
  delayMs: number
): (...args: Parameters<T>) => Promise<ReturnType<T>> {
  let timeoutId: TimerHandle | null = null;
  let lastPromise: Promise<any> | null = null;

  return (...args: Parameters<T>) => {
    if (timeoutId !== null) {
      clearTimeout(timeoutId);
    }

    lastPromise = new Promise((resolve, reject) => {
      timeoutId = setTimeout(() => {
        try {
          const result = fn(...args);
          resolve(result);
        } catch (error) {
          reject(error);
        }
        timeoutId = null;
      }, delayMs);
    });

    return lastPromise;
  };
}

/**
 * Throttle - executes at most once per interval
 */
export function throttle<T extends UnknownFunction>(
  fn: T,
  intervalMs: number
): (...args: Parameters<T>) => void {
  let lastExecute = 0;
  let timeoutId: TimerHandle | null = null;

  return (...args: Parameters<T>) => {
    const now = Date.now();
    const shouldExecuteNow = now - lastExecute >= intervalMs;

    if (shouldExecuteNow) {
      fn(...args);
      lastExecute = now;
      if (timeoutId !== null) {
        clearTimeout(timeoutId);
        timeoutId = null;
      }
    } else {
      if (timeoutId !== null) {
        clearTimeout(timeoutId);
      }
      timeoutId = setTimeout(() => {
        fn(...args);
        lastExecute = Date.now();
        timeoutId = null;
      }, intervalMs - (now - lastExecute));
    }
  };
}

/**
 * Rate limiter - allow N calls per time window
 */
export class RateLimiter {
  private calls: number[] = [];
  private readonly maxCalls: number;
  private readonly windowMs: number;

  constructor(maxCalls: number, windowMs: number) {
    this.maxCalls = maxCalls;
    this.windowMs = windowMs;
  }

  /**
   * Check if action is allowed (and count it if so)
   */
  allow(): boolean {
    const now = Date.now();
    // Remove old calls outside window
    this.calls = this.calls.filter(t => now - t < this.windowMs);

    if (this.calls.length < this.maxCalls) {
      this.calls.push(now);
      return true;
    }

    return false;
  }

  /**
   * Reset counter
   */
  reset(): void {
    this.calls = [];
  }

  /**
   * Get current calls count in window
   */
  getCount(): number {
    return this.calls.length;
  }
}

/**
 * Batch executor - collect calls and execute in batch
 */
export class BatchExecutor<T> {
  private batch: T[] = [];
  private timeoutId: TimerHandle | null = null;
  private readonly maxBatchSize: number;
  private readonly delayMs: number;
  private readonly executor: (items: T[]) => Promise<void>;

  constructor(
    maxBatchSize: number,
    delayMs: number,
    executor: (items: T[]) => Promise<void>
  ) {
    this.maxBatchSize = maxBatchSize;
    this.delayMs = delayMs;
    this.executor = executor;
  }

  /**
   * Add item to batch
   */
  add(item: T): void {
    this.batch.push(item);

    // If batch is full, execute immediately
    if (this.batch.length >= this.maxBatchSize) {
      this.flush();
      return;
    }

    // Schedule execution if not already scheduled
    if (this.timeoutId === null) {
      this.timeoutId = setTimeout(() => this.flush(), this.delayMs);
    }
  }

  /**
   * Execute batch immediately
   */
  async flush(): Promise<void> {
    if (this.timeoutId !== null) {
      clearTimeout(this.timeoutId);
      this.timeoutId = null;
    }

    if (this.batch.length === 0) {
      return;
    }

    const itemsToProcess = [...this.batch];
    this.batch = [];

    try {
      await this.executor(itemsToProcess);
    } catch (error) {
      console.error("[BatchExecutor] Error executing batch:", error);
      // Re-add items on failure for retry
      this.batch.unshift(...itemsToProcess);
    }
  }

  /**
   * Get current batch size
   */
  getSize(): number {
    return this.batch.length;
  }

  /**
   * Cleanup - flush and clear pending timeout
   */
  destroy(): void {
    if (this.timeoutId !== null) {
      clearTimeout(this.timeoutId);
      this.timeoutId = null;
    }
    this.batch = [];
  }
}
