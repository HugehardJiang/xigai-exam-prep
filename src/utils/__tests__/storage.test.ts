import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  EBBINGHAUS_INTERVALS_MS,
  WRONG_BOOK_SPACED_GAP_MS,
  applyAnswerRecord,
  buildBackupPayload,
  getLocalDateKey,
  getWrongBookCooldownRemainingMs,
  isDueForEbbinghaus,
  loadCommunityPromptSeen,
  loadFontScale,
  loadMigrationNoticeSeen,
  loadMockPriorityMode,
  loadOnboardingSeen,
  loadRecords,
  loadScratchpad,
  loadWrongBookMode,
  loadZenMode,
  onStorageError,
  recordDailyActivity,
  saveCommunityPromptSeen,
  saveFontScale,
  saveMigrationNoticeSeen,
  saveMockPriorityMode,
  saveOnboardingSeen,
  saveRecords,
  saveScratchpad,
  saveWrongBookMode,
  saveZenMode,
  toggleBookmarkRecord,
  validateAndParseBackup,
  type DailyStats,
} from '../storage';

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
      return Array.from(store.keys())[index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(key, String(value));
    },
  };
}

describe('storage domain logic', () => {
  const originalLocalStorage = globalThis.localStorage;

  beforeEach(() => {
    Object.defineProperty(globalThis, 'localStorage', {
      value: createMemoryStorage(),
      configurable: true,
      writable: true,
    });
  });

  afterEach(() => {
    Object.defineProperty(globalThis, 'localStorage', {
      value: originalLocalStorage,
      configurable: true,
      writable: true,
    });
  });

  it('enforces 30m spaced gate for automatic graduation while preserving mastered archive & manual mode', () => {
    const t0 = 1_700_000_000_000;
    const wrongOutcome = applyAnswerRecord({}, 'q1', false, 12, t0, 'spaced');
    expect(wrongOutcome.addedToWrongBook).toBe(true);
    expect(wrongOutcome.record.inWrongBook).toBe(true);
    expect(wrongOutcome.record.ebbinghausStage).toBe(0);
    expect(wrongOutcome.record.nextReviewAt).toBe(t0 + EBBINGHAUS_INTERVALS_MS[0]);

    // 1st correct right after error
    const firstRight = applyAnswerRecord(
      wrongOutcome.nextRecords,
      'q1',
      true,
      8,
      t0 + 10_000,
      'spaced',
    );
    expect(firstRight.removedFromWrongBook).toBe(false);
    expect(firstRight.awaitingSpacedConfirm).toBe(false);
    expect(firstRight.record.inWrongBook).toBe(true);
    expect(firstRight.record.consecutiveCorrect).toBe(1);
    expect(firstRight.record.lastCorrectAt).toBe(t0 + 10_000);
    expect(getWrongBookCooldownRemainingMs(firstRight.record, t0 + 10_000)).toBe(
      WRONG_BOOK_SPACED_GAP_MS,
    );

    // 2nd correct 10s later (< 30 min): stays in active wrongBook & preserves first anchor
    const shortTermRight = applyAnswerRecord(
      firstRight.nextRecords,
      'q1',
      true,
      6,
      t0 + 20_000,
      'spaced',
    );
    expect(shortTermRight.removedFromWrongBook).toBe(false);
    expect(shortTermRight.awaitingSpacedConfirm).toBe(true);
    expect(shortTermRight.spacedRemainingMin).toBe(30);
    expect(shortTermRight.record.inWrongBook).toBe(true);
    expect(shortTermRight.record.lastCorrectAt).toBe(t0 + 10_000);

    // 3rd correct >= 30 min after first anchor: graduates to mastered archive while keeping wrongCount
    const spacedRight = applyAnswerRecord(
      shortTermRight.nextRecords,
      'q1',
      true,
      5,
      t0 + 10_000 + WRONG_BOOK_SPACED_GAP_MS,
      'spaced',
    );
    expect(spacedRight.removedFromWrongBook).toBe(true);
    expect(spacedRight.awaitingSpacedConfirm).toBe(false);
    expect(spacedRight.record.inWrongBook).toBe(false);
    expect(spacedRight.record.wrongCount).toBe(1);

    // Relapse on a previously mastered question brings it back to active wrongBook
    const relapse = applyAnswerRecord(
      spacedRight.nextRecords,
      'q1',
      false,
      7,
      t0 + 20_000 + WRONG_BOOK_SPACED_GAP_MS,
      'spaced',
    );
    expect(relapse.record.inWrongBook).toBe(true);
    expect(relapse.record.wrongCount).toBe(2);
    expect(relapse.record.consecutiveCorrect).toBe(0);
    expect(relapse.record.lastCorrectAt).toBeNull();

    // Manual mode never auto-graduates regardless of elapsed time or streak
    const m1 = applyAnswerRecord(relapse.nextRecords, 'q1', true, 5, t0 + 3_000_000, 'manual');
    const m2 = applyAnswerRecord(m1.nextRecords, 'q1', true, 5, t0 + 9_000_000, 'manual');
    const m3 = applyAnswerRecord(m2.nextRecords, 'q1', true, 5, t0 + 15_000_000, 'manual');
    expect(m3.removedFromWrongBook).toBe(false);
    expect(m3.record.inWrongBook).toBe(true);
    expect(m3.record.consecutiveCorrect).toBe(3);

    expect(loadWrongBookMode()).toBe('spaced');
    saveWrongBookMode('manual');
    expect(loadWrongBookMode()).toBe('manual');
  });

  it('toggles bookmark state for new and existing records', () => {
    const map1 = toggleBookmarkRecord({}, 'q-new', 5000);
    expect(map1['q-new'].bookmarked).toBe(true);
    const map2 = toggleBookmarkRecord(map1, 'q-new', 6000);
    expect(map2['q-new'].bookmarked).toBe(false);
  });

  it('evaluates Ebbinghaus due status accurately', () => {
    const rec = applyAnswerRecord({}, 'q1', false, 5, 1000).record;
    expect(isDueForEbbinghaus(rec, 1000 + EBBINGHAUS_INTERVALS_MS[0] - 1)).toBe(false);
    expect(isDueForEbbinghaus(rec, 1000 + EBBINGHAUS_INTERVALS_MS[0])).toBe(true);
  });

  it('tracks daily streaks, rollover, and triggers goal celebration once', () => {
    const day1 = new Date(2026, 0, 1, 10, 0, 0);
    const day2 = new Date(2026, 0, 2, 10, 0, 0);
    const day4 = new Date(2026, 0, 4, 10, 0, 0);

    let stats: DailyStats = {
      date: getLocalDateKey(day1),
      answered: 0,
      correct: 0,
      streakDays: 0,
      lastStudyDate: null,
      dailyGoal: 2,
      bestCombo: 0,
    };

    const r1 = recordDailyActivity(stats, true, 1, day1);
    stats = r1.nextStats;
    expect(stats.streakDays).toBe(1);
    expect(r1.justReachedDailyGoal).toBe(false);

    const r2 = recordDailyActivity(stats, true, 2, day1);
    stats = r2.nextStats;
    expect(r2.justReachedDailyGoal).toBe(true);
    expect(stats.bestCombo).toBe(2);

    const r3 = recordDailyActivity(stats, false, 0, day1);
    stats = r3.nextStats;
    expect(r3.justReachedDailyGoal).toBe(false);

    const rDay2 = recordDailyActivity(stats, true, 1, day2);
    expect(rDay2.nextStats.streakDays).toBe(2);

    const rDay4 = recordDailyActivity(rDay2.nextStats, true, 1, day4);
    expect(rDay4.nextStats.streakDays).toBe(1);
  });

  it('roundtrips valid backups and rejects malformed payloads', () => {
    const payload = buildBackupPayload({
      examDate: '2026-01-06',
      records: applyAnswerRecord({}, 'q1', true, 5, 1000).nextRecords,
      examHistory: [],
      customNotes: {},
    });
    const parsed = validateAndParseBackup(JSON.stringify(payload));
    expect(parsed.examDate).toBe('2026-01-06');
    expect(parsed.records.q1.correctCount).toBe(1);

    expect(() => validateAndParseBackup('not-json')).toThrow(/JSON 格式无效/);
    expect(() => validateAndParseBackup(JSON.stringify({ app: 'other', records: {} }))).toThrow(
      /有效备份文件/,
    );
    expect(() => validateAndParseBackup(JSON.stringify({ app: 'xigai-exam-prep' }))).toThrow(
      /缺少做题记录/,
    );
  });

  it('persists records and notifies listeners on quota errors', () => {
    const sample = applyAnswerRecord({}, 'q9', true, 4, 2000).nextRecords;
    saveRecords(sample);
    expect(loadRecords().q9.correctCount).toBe(1);

    const errors: { key: string; reason: string }[] = [];
    const unsubscribe = onStorageError((err) => errors.push(err));

    Object.defineProperty(globalThis, 'localStorage', {
      value: {
        ...createMemoryStorage(),
        setItem() {
          const err = new Error('Quota exceeded');
          err.name = 'QuotaExceededError';
          throw err;
        },
      },
      configurable: true,
      writable: true,
    });

    saveRecords(sample);
    unsubscribe();

    expect(errors).toEqual([{ key: 'xigai_prep_v1_records', reason: 'quota' }]);
  });

  it('persists zen mode, font scale, and scratchpad text safely', () => {
    expect(loadZenMode()).toBe(false);
    saveZenMode(true);
    expect(loadZenMode()).toBe(true);

    expect(loadFontScale()).toBe('normal');
    saveFontScale('large');
    expect(loadFontScale()).toBe('large');
    saveFontScale('xlarge');
    expect(loadFontScale()).toBe('xlarge');

    expect(loadScratchpad()).toBe('');
    saveScratchpad('实践是检验真理的唯一标准');
    expect(loadScratchpad()).toBe('实践是检验真理的唯一标准');

    expect(loadOnboardingSeen()).toBe(false);
    saveOnboardingSeen(true);
    expect(loadOnboardingSeen()).toBe(true);
    saveOnboardingSeen(false);
    expect(loadOnboardingSeen()).toBe(false);

    expect(loadCommunityPromptSeen()).toBe(false);
    saveCommunityPromptSeen(true);
    expect(loadCommunityPromptSeen()).toBe(true);
    saveCommunityPromptSeen(false);
    expect(loadCommunityPromptSeen()).toBe(false);

    expect(loadMockPriorityMode()).toBe(true);
    saveMockPriorityMode(false);
    expect(loadMockPriorityMode()).toBe(false);
    saveMockPriorityMode(true);
    expect(loadMockPriorityMode()).toBe(true);

    expect(loadMigrationNoticeSeen()).toBe(false);
    saveMigrationNoticeSeen(true);
    expect(loadMigrationNoticeSeen()).toBe(true);
    saveMigrationNoticeSeen(false);
    expect(loadMigrationNoticeSeen()).toBe(false);
  });
});
