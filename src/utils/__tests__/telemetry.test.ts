import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  TelemetryCollector,
  fetchTelemetryStats,
  loadTelemetryEnabled,
  saveTelemetryEnabled,
} from '../telemetry';

function createMemoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear() {
      store.clear();
    },
    getItem(key: string) {
      return store.has(key) ? store.get(key)! : null;
    },
    key(index: number) {
      return [...store.keys()][index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(key, String(value));
    },
  };
}

describe('telemetry client', () => {
  beforeEach(() => {
    vi.stubGlobal('localStorage', createMemoryStorage());
    vi.stubGlobal('window', {
      location: { protocol: 'https:' },
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('persists opt-in preference and defaults to enabled', () => {
    expect(loadTelemetryEnabled()).toBe(true);
    saveTelemetryEnabled(false);
    expect(loadTelemetryEnabled()).toBe(false);
    saveTelemetryEnabled(true);
    expect(loadTelemetryEnabled()).toBe(true);
  });

  it('ignores file:// or disabled state cleanly without throwing', async () => {
    const collector = new TelemetryCollector(false);
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response('{}', { status: 202 }));
    collector.record({
      questionId: 'xigai-ch0-s1-s-001',
      selected: ['C'],
      durationMs: 4200,
      attemptNumber: 1,
      source: 'practice',
    });
    collector.flush(false);
    expect(fetchSpy).not.toHaveBeenCalled();

    vi.stubGlobal('window', { location: { protocol: 'file:' } });
    expect(await fetchTelemetryStats()).toBeNull();

    vi.stubGlobal('window', { location: { protocol: 'https:' } });
    vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(new Error('offline'));
    expect(await fetchTelemetryStats()).toBeNull();
  });

  it('batches cold first-exposure events and filters out non-first attempts / wrong_book', () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response('{"ok":true}', { status: 202 }));

    const collector = new TelemetryCollector(true);
    collector.record({
      questionId: 'q-wrongbook',
      selected: ['A'],
      durationMs: 3000,
      attemptNumber: 1,
      source: 'wrong_book',
    });
    collector.record({
      questionId: 'q-repeat',
      selected: ['B'],
      durationMs: 3000,
      attemptNumber: 2,
      source: 'practice',
    });
    collector.record({
      questionId: 'q-valid',
      selected: ['C'],
      durationMs: 4500,
      attemptNumber: 1,
      source: 'practice',
    });

    collector.flush(false);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [, init] = fetchSpy.mock.calls[0];
    const parsed = JSON.parse(String(init?.body));
    expect(parsed.events).toHaveLength(1);
    expect(parsed.events[0].questionId).toBe('q-valid');
  });

  it('coalesces latest question quality votes and flushes answers before votes', () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response('{"ok":true}', { status: 202 }));

    const collector = new TelemetryCollector(true);
    collector.record({
      questionId: 'q-v-1',
      selected: ['A'],
      durationMs: 4000,
      attemptNumber: 1,
      source: 'practice',
    });
    collector.recordVote({ questionId: 'q-v-1', vote: 'gem', durationMs: 4000 });
    collector.recordVote({ questionId: 'q-v-1', vote: 'trash', durationMs: 4000 });

    collector.flushVotes(false);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(fetchSpy.mock.calls[0][0]).toBe('./api/telemetry/events');
    expect(fetchSpy.mock.calls[1][0]).toBe('./api/telemetry/votes');
    const votePayload = JSON.parse(String(fetchSpy.mock.calls[1][1]?.body));
    expect(votePayload.votes).toHaveLength(1);
    expect(votePayload.votes[0].vote).toBe('trash');
  });
});
