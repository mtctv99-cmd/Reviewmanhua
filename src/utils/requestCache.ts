/**
 * Simple request cache layer to deduplicate API calls
 * Prevents same endpoints from being called multiple times in rapid succession
 */

import { fetchJson } from "../api/client";

interface CacheEntry<T> {
  data: T;
  expiry: number;
}

class RequestCache {
  private cache = new Map<string, CacheEntry<any>>();
  private readonly defaultTtl: number;

  constructor(ttlMs: number = 5000) {
    this.defaultTtl = ttlMs;
  }

  /**
   * Get cached value if not expired
   */
  get<T>(key: string): T | null {
    const entry = this.cache.get(key);
    if (!entry) return null;

    if (Date.now() > entry.expiry) {
      this.cache.delete(key);
      return null;
    }

    return entry.data as T;
  }

  /**
   * Set value in cache with TTL
   */
  set<T>(key: string, data: T, ttlMs?: number): void {
    const expiry = Date.now() + (ttlMs ?? this.defaultTtl);
    this.cache.set(key, { data, expiry });
  }

  /**
   * Clear specific cache entry
   */
  clear(key: string): void {
    this.cache.delete(key);
  }

  /**
   * Clear all cache
   */
  clearAll(): void {
    this.cache.clear();
  }

  /**
   * Get cache stats for debugging
   */
  getStats() {
    return {
      size: this.cache.size,
      entries: Array.from(this.cache.keys()),
    };
  }
}

// Global cache instance with 5-8 second TTL
export const apiCache = new RequestCache(6000);

/**
 * Wrapper for fetchJson that uses cache
 * Can be used as drop-in replacement for fetchJson where appropriate
 */
export async function fetchJsonCached<T>(
  url: string,
  options?: RequestInit & { skipCache?: boolean; cacheTtl?: number }
): Promise<T> {
  // Don't cache non-GET requests or when explicitly disabled
  const method = options?.method?.toUpperCase() ?? "GET";
  const skipCache = options?.skipCache === true;
  const shouldCache = method === "GET" && !skipCache;

  if (shouldCache) {
    const cached = apiCache.get<T>(url);
    if (cached !== null) {
      console.debug(`[RequestCache] Cache hit for ${url}`);
      return cached;
    }
  }

  const data = await fetchJson<T>(url, options);

  if (shouldCache) {
    const ttl = options?.cacheTtl ?? 6000;
    apiCache.set(url, data, ttl);
    console.debug(`[RequestCache] Cached ${url} for ${ttl}ms`);
  }

  return data;
}

/**
 * Deduplication helper: prevent simultaneous requests to same endpoint
 */
class RequestDeduplicator {
  private pending = new Map<string, Promise<any>>();

  /**
   * Execute fetch only once, other calls wait for same result
   */
  async dedupe<T>(
    key: string,
    fetchFn: () => Promise<T>
  ): Promise<T> {
    // If request already in flight, wait for it
    if (this.pending.has(key)) {
      return this.pending.get(key)!;
    }

    // Start new request
    const promise = fetchFn()
      .finally(() => {
        this.pending.delete(key);
      });

    this.pending.set(key, promise);
    return promise;
  }
}

export const requestDeduplicator = new RequestDeduplicator();
