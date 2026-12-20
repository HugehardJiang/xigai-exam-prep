import type {
  BackupPayload,
  BankFilter,
  MockExamRecord,
  QuestionRecord,
  QuestionVote,
  SectionNote,
  ThemeMode,
  WrongBookMode,
} from '../types';

export const STORAGE_KEYS = {
  RECORDS: 'xigai_prep_v1_records',
  EXAM_HISTORY: 'xigai_prep_v1_exam_history',
  CUSTOM_NOTES: 'xigai_prep_v1_custom_notes',
  THEME: 'xigai_prep_v1_theme',
  EXAM_DATE: 'xigai_prep_v1_exam_date',
  LAST_SECTION: 'xigai_prep_v1_last_section',
  ACTIVE_BANK: 'xigai_prep_v1_active_bank',
  DAILY_STATS: 'xigai_prep_v1_daily_stats',
  MASTERED_POINTS: 'xigai_prep_v1_mastered_points',
  SOUND_ENABLED: 'xigai_prep_v1_sound_enabled',
  DEDUPE_ENABLED: 'xigai_prep_v1_dedupe',
  AUTO_ADVANCE: 'xigai_prep_v1_auto_advance',
  SECTION_CURSORS: 'xigai_prep_v1_section_cursors',
  SIDE_ISLAND: 'xigai_prep_v1_side_island',
  ZEN_MODE: 'xigai_prep_v1_zen_mode',
  FONT_SCALE: 'xigai_prep_v1_font_scale',
  SCRATCHPAD: 'xigai_prep_v1_scratchpad',
  VAULT_KEY: 'xigai_prep_v1_vault_key',
  ONBOARDING_SEEN: 'xigai_prep_v1_onboarding_seen',
  QUESTION_VOTES: 'xigai_question_votes_v1',
  SKIP_LOW_VALUE: 'xigai_skip_low_value_v1',
  WRONG_BOOK_MODE: 'xigai_wrong_book_mode_v1',
  COMMUNITY_PROMPT_SEEN: 'xigai_prep_v1_qq_group_1140860209_seen',
  MOCK_PRIORITY_MODE: 'xigai_prep_v1_mock_priority_mode',
  MIGRATION_NOTICE_SEEN: 'xigai_prep_v1_migration_sz_seen',
} as const;

export const NEW_SIZHENG_URL = 'https://sz.buugoo.com/';

export const QQ_GROUP_NUMBER = '1140860209';

export const WRONG_BOOK_SPACED_GAP_MS = 30 * 60 * 1000;

export type FontScale = 'normal' | 'large' | 'xlarge';

/**
 * Ebbinghaus interval ladder (ms) tuned for intensive final-exam sprint:
 * Stage 0 -> 5 min
 * Stage 1 -> 30 min
 * Stage 2 -> 12 hours
 * Stage 3 -> 24 hours (1 day)
 * Stage 4 -> 48 hours (2 days)
 * Stage 5 -> 96 hours (4 days)
 * Stage 6 -> 168 hours (7 days)
 */
export const EBBINGHAUS_INTERVALS_MS = [
  5 * 60 * 1000,
  30 * 60 * 1000,
  12 * 60 * 60 * 1000,
  24 * 60 * 60 * 1000,
  48 * 60 * 60 * 1000,
  96 * 60 * 60 * 1000,
  168 * 60 * 60 * 1000,
] as const;

export const EBBINGHAUS_STAGE_LABELS = [
  '5 分钟后',
  '30 分钟后',
  '12 小时后',
  '1 天后',
  '2 天后',
  '4 天后',
  '7 天后',
] as const;

export type StorageErrorReason = 'quota' | 'unknown';
export type StorageErrorListener = (error: { key: string; reason: StorageErrorReason }) => void;

const storageErrorListeners = new Set<StorageErrorListener>();

export function onStorageError(listener: StorageErrorListener): () => void {
  storageErrorListeners.add(listener);
  return () => {
    storageErrorListeners.delete(listener);
  };
}

function isQuotaError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const e = err as { name?: string; code?: number };
  return (
    e.name === 'QuotaExceededError' ||
    e.name === 'NS_ERROR_DOM_QUOTA_REACHED' ||
    e.code === 22 ||
    e.code === 1014
  );
}

function notifyStorageError(key: string, err: unknown): void {
  const reason: StorageErrorReason = isQuotaError(err) ? 'quota' : 'unknown';
  for (const listener of storageErrorListeners) {
    try {
      listener({ key, reason });
    } catch {
      // Never let a listener break storage callers
    }
  }
}

function safeReadJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function safeSetString(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch (err) {
    notifyStorageError(key, err);
  }
}

function safeWriteJson<T>(key: string, value: T): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (err) {
    notifyStorageError(key, err);
  }
}

export function loadRecords(): Record<string, QuestionRecord> {
  return safeReadJson<Record<string, QuestionRecord>>(STORAGE_KEYS.RECORDS, {});
}

export function saveRecords(records: Record<string, QuestionRecord>): void {
  safeWriteJson(STORAGE_KEYS.RECORDS, records);
}

export function loadExamHistory(): MockExamRecord[] {
  return safeReadJson<MockExamRecord[]>(STORAGE_KEYS.EXAM_HISTORY, []);
}

export function saveExamHistory(history: MockExamRecord[]): void {
  safeWriteJson(STORAGE_KEYS.EXAM_HISTORY, history);
}

export function loadCustomNotes(): Record<string, SectionNote> {
  return safeReadJson<Record<string, SectionNote>>(STORAGE_KEYS.CUSTOM_NOTES, {});
}

export function saveCustomNotes(notes: Record<string, SectionNote>): void {
  safeWriteJson(STORAGE_KEYS.CUSTOM_NOTES, notes);
}

export function loadTheme(): ThemeMode {
  try {
    const stored = localStorage.getItem(STORAGE_KEYS.THEME);
    if (stored === 'dark' || stored === 'light') return stored;
    if (
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-color-scheme: dark)').matches
    ) {
      return 'dark';
    }
  } catch {
    // ignore
  }
  return 'light';
}

export function saveTheme(theme: ThemeMode): void {
  safeSetString(STORAGE_KEYS.THEME, theme);
}

export function getDefaultExamDate(): string {
  const now = new Date();
  const year = now.getFullYear();
  const candidate = new Date(year, 0, 6);
  // If Jan 6 of current year has passed, default to Jan 6 of next year
  if (candidate.getTime() < new Date(year, now.getMonth(), now.getDate()).getTime()) {
    return `${year + 1}-01-06`;
  }
  return `${year}-01-06`;
}

export function loadExamDate(): string {
  try {
    const saved = localStorage.getItem(STORAGE_KEYS.EXAM_DATE);
    if (saved && /^\d{4}-\d{2}-\d{2}$/.test(saved)) return saved;
  } catch {
    // ignore
  }
  return getDefaultExamDate();
}

export function saveExamDate(dateStr: string): void {
  safeSetString(STORAGE_KEYS.EXAM_DATE, dateStr);
}

export function loadLastSection(fallback = 'ch0-s1'): string {
  try {
    return localStorage.getItem(STORAGE_KEYS.LAST_SECTION) || fallback;
  } catch {
    return fallback;
  }
}

export function saveLastSection(sectionId: string): void {
  safeSetString(STORAGE_KEYS.LAST_SECTION, sectionId);
}

export function loadActiveBank(fallback: BankFilter = 'all'): BankFilter {
  try {
    const val = localStorage.getItem(STORAGE_KEYS.ACTIVE_BANK);
    if (val && val.trim().length > 0) {
      return val.trim();
    }
  } catch {
    // ignore
  }
  return fallback;
}

export function saveActiveBank(bank: BankFilter): void {
  safeSetString(STORAGE_KEYS.ACTIVE_BANK, bank);
}

export interface RecordAnswerOutcome {
  nextRecords: Record<string, QuestionRecord>;
  record: QuestionRecord;
  removedFromWrongBook: boolean;
  addedToWrongBook: boolean;
  awaitingSpacedConfirm: boolean;
  spacedRemainingMin: number;
}

/**
 * Compute remaining cooldown (ms) before a wrong-book item with >=1 consecutive
 * correct answer can auto-graduate under spaced consolidation mode.
 */
export function getWrongBookCooldownRemainingMs(
  record: QuestionRecord | undefined,
  now = Date.now(),
): number {
  if (!record || !record.inWrongBook || record.consecutiveCorrect < 1) return 0;
  const anchor = record.lastCorrectAt ?? record.lastAttemptAt;
  if (!anchor) return 0;
  return Math.max(0, WRONG_BOOK_SPACED_GAP_MS - (now - anchor));
}

/**
 * Pure update for recording an answered question:
 * - On wrong: resets consecutiveCorrect to 0, puts into wrong book (active), clears lastCorrectAt,
 *   and resets Ebbinghaus stage to 0 (+5min).
 * - On correct: increments consecutiveCorrect, advances Ebbinghaus stage, and if inWrongBook:
 *   - in 'spaced' mode (default): graduates to mastered archive only when consecutiveCorrect >= 2
 *     AND >= 30 minutes have elapsed since the consolidation anchor correct answer.
 *   - in 'manual' mode: stays in active wrong book until explicitly marked mastered by user.
 */
export function applyAnswerRecord(
  records: Record<string, QuestionRecord>,
  questionId: string,
  isCorrect: boolean,
  durationSec?: number,
  now = Date.now(),
  wrongBookMode: WrongBookMode = 'spaced',
): RecordAnswerOutcome {
  const prev = records[questionId];
  const wasInWrongBook = prev?.inWrongBook ?? false;

  let nextRecord: QuestionRecord;
  let removedFromWrongBook = false;
  let addedToWrongBook = false;
  let awaitingSpacedConfirm = false;
  let spacedRemainingMin = 0;

  if (isCorrect) {
    const nextConsecutive = (prev?.consecutiveCorrect ?? 0) + 1;
    const prevStage = prev?.ebbinghausStage ?? 0;
    const nextStage = prev ? Math.min(prevStage + 1, EBBINGHAUS_INTERVALS_MS.length - 1) : 2; // First-try correct jumps straight to 12h interval
    const nextReviewAt = now + EBBINGHAUS_INTERVALS_MS[nextStage];

    const anchorTs =
      prev?.lastCorrectAt ?? (prev && prev.consecutiveCorrect > 0 ? prev.lastAttemptAt : null);

    let nextInWrongBook = wasInWrongBook;
    let nextLastCorrectAt: number | null = now;

    if (wasInWrongBook && nextConsecutive >= 2) {
      if (wrongBookMode === 'spaced') {
        const elapsed = anchorTs !== null ? now - anchorTs : WRONG_BOOK_SPACED_GAP_MS;
        if (elapsed >= WRONG_BOOK_SPACED_GAP_MS) {
          nextInWrongBook = false;
          removedFromWrongBook = true;
        } else {
          awaitingSpacedConfirm = true;
          spacedRemainingMin = Math.max(1, Math.ceil((WRONG_BOOK_SPACED_GAP_MS - elapsed) / 60000));
          // Preserve first-correct anchor so short-term retries don't push the 30-min gate further out
          nextLastCorrectAt = anchorTs;
        }
      }
    } else if (wasInWrongBook && anchorTs !== null && nextConsecutive > 1) {
      nextLastCorrectAt = anchorTs;
    }

    nextRecord = {
      questionId,
      attempts: (prev?.attempts ?? 0) + 1,
      correctCount: (prev?.correctCount ?? 0) + 1,
      wrongCount: prev?.wrongCount ?? 0,
      consecutiveCorrect: nextConsecutive,
      inWrongBook: nextInWrongBook,
      bookmarked: prev?.bookmarked ?? false,
      ebbinghausStage: nextStage,
      nextReviewAt,
      lastAttemptAt: now,
      lastCorrectAt: nextLastCorrectAt,
      lastWrongAt: prev?.lastWrongAt ?? null,
      lastResult: 'correct',
      lastDurationSec: durationSec,
    };
  } else {
    addedToWrongBook = !wasInWrongBook;
    nextRecord = {
      questionId,
      attempts: (prev?.attempts ?? 0) + 1,
      correctCount: prev?.correctCount ?? 0,
      wrongCount: (prev?.wrongCount ?? 0) + 1,
      consecutiveCorrect: 0,
      inWrongBook: true,
      bookmarked: prev?.bookmarked ?? false,
      ebbinghausStage: 0,
      nextReviewAt: now + EBBINGHAUS_INTERVALS_MS[0],
      lastAttemptAt: now,
      lastCorrectAt: null,
      lastWrongAt: now,
      lastResult: 'wrong',
      lastDurationSec: durationSec,
    };
  }

  return {
    nextRecords: {
      ...records,
      [questionId]: nextRecord,
    },
    record: nextRecord,
    removedFromWrongBook,
    addedToWrongBook,
    awaitingSpacedConfirm,
    spacedRemainingMin,
  };
}

export function toggleBookmarkRecord(
  records: Record<string, QuestionRecord>,
  questionId: string,
  now = Date.now(),
): Record<string, QuestionRecord> {
  const prev = records[questionId];
  const nextBookmarked = !(prev?.bookmarked ?? false);
  const next: QuestionRecord = prev
    ? { ...prev, bookmarked: nextBookmarked }
    : {
        questionId,
        attempts: 0,
        correctCount: 0,
        wrongCount: 0,
        consecutiveCorrect: 0,
        inWrongBook: false,
        bookmarked: nextBookmarked,
        ebbinghausStage: 0,
        nextReviewAt: null,
        lastAttemptAt: now,
        lastWrongAt: null,
        lastResult: 'correct',
      };
  return {
    ...records,
    [questionId]: next,
  };
}

export function isDueForEbbinghaus(record: QuestionRecord | undefined, now = Date.now()): boolean {
  if (!record || !record.nextReviewAt) return false;
  if (record.inWrongBook) return record.nextReviewAt <= now;
  // Also surface items whose review interval has elapsed after a prior attempt
  return record.wrongCount > 0 && record.nextReviewAt <= now;
}

export function buildBackupPayload(params: {
  examDate: string;
  records: Record<string, QuestionRecord>;
  examHistory: MockExamRecord[];
  customNotes: Record<string, SectionNote>;
}): BackupPayload {
  return {
    app: 'xigai-exam-prep',
    version: 1,
    exportedAt: new Date().toISOString(),
    examDate: params.examDate,
    records: params.records,
    examHistory: params.examHistory,
    customNotes: params.customNotes,
  };
}

export function validateAndParseBackup(rawJson: string): BackupPayload {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawJson);
  } catch {
    throw new Error('JSON 格式无效，请检查备份文件内容');
  }

  if (!parsed || typeof parsed !== 'object') {
    throw new Error('备份文件结构无效');
  }
  const obj = parsed as Record<string, unknown>;
  if (obj.app !== 'xigai-exam-prep') {
    throw new Error('不是《习概备考通》的有效备份文件（缺少 app 标识）');
  }
  if (!obj.records || typeof obj.records !== 'object' || Array.isArray(obj.records)) {
    throw new Error('备份文件缺少做题记录 (records)');
  }

  return {
    app: 'xigai-exam-prep',
    version: typeof obj.version === 'number' ? obj.version : 1,
    exportedAt: typeof obj.exportedAt === 'string' ? obj.exportedAt : new Date().toISOString(),
    examDate: typeof obj.examDate === 'string' ? obj.examDate : getDefaultExamDate(),
    records: obj.records as Record<string, QuestionRecord>,
    examHistory: Array.isArray(obj.examHistory) ? (obj.examHistory as MockExamRecord[]) : [],
    customNotes:
      obj.customNotes && typeof obj.customNotes === 'object' && !Array.isArray(obj.customNotes)
        ? (obj.customNotes as Record<string, SectionNote>)
        : {},
  };
}

export function formatRelativeTime(timestamp: number, now = Date.now()): string {
  const diff = timestamp - now;
  const absMin = Math.round(Math.abs(diff) / 60000);
  if (absMin < 1) return diff >= 0 ? '即将到期' : '刚刚到期';
  if (absMin < 60) return diff >= 0 ? `${absMin} 分钟后` : `已过期 ${absMin} 分钟`;
  const absHr = Math.round(absMin / 60);
  if (absHr < 48) return diff >= 0 ? `${absHr} 小时后` : `已过期 ${absHr} 小时`;
  const absDay = Math.round(absHr / 24);
  return diff >= 0 ? `${absDay} 天后` : `已过期 ${absDay} 天`;
}

export interface DailyStats {
  date: string;
  answered: number;
  correct: number;
  streakDays: number;
  lastStudyDate: string | null;
  dailyGoal: number;
  bestCombo: number;
}

export function getLocalDateKey(now = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function getYesterdayKey(todayKey: string): string {
  const [y, m, d] = todayKey.split('-').map(Number);
  const dt = new Date(y, m - 1, d - 1);
  return getLocalDateKey(dt);
}

export function loadDailyStats(now = new Date()): DailyStats {
  const today = getLocalDateKey(now);
  const yesterday = getYesterdayKey(today);
  const fallback: DailyStats = {
    date: today,
    answered: 0,
    correct: 0,
    streakDays: 0,
    lastStudyDate: null,
    dailyGoal: 30,
    bestCombo: 0,
  };

  const saved = safeReadJson<Partial<DailyStats> | null>(STORAGE_KEYS.DAILY_STATS, null);
  if (!saved) return fallback;

  const dailyGoal =
    typeof saved.dailyGoal === 'number' && saved.dailyGoal > 0 ? saved.dailyGoal : 30;
  const bestCombo = typeof saved.bestCombo === 'number' ? saved.bestCombo : 0;
  const lastStudyDate = typeof saved.lastStudyDate === 'string' ? saved.lastStudyDate : null;
  const prevStreak = typeof saved.streakDays === 'number' ? saved.streakDays : 0;

  if (saved.date === today) {
    return {
      date: today,
      answered: typeof saved.answered === 'number' ? saved.answered : 0,
      correct: typeof saved.correct === 'number' ? saved.correct : 0,
      streakDays: prevStreak,
      lastStudyDate,
      dailyGoal,
      bestCombo,
    };
  }

  // New day rollover: preserve streak if studied yesterday, else reset streak to 0
  const preservedStreak = lastStudyDate === yesterday ? prevStreak : 0;
  return {
    date: today,
    answered: 0,
    correct: 0,
    streakDays: preservedStreak,
    lastStudyDate,
    dailyGoal,
    bestCombo,
  };
}

export function saveDailyStats(stats: DailyStats): void {
  safeWriteJson(STORAGE_KEYS.DAILY_STATS, stats);
}

export function recordDailyActivity(
  stats: DailyStats,
  isCorrect: boolean,
  combo = 0,
  now = new Date(),
): { nextStats: DailyStats; justReachedDailyGoal: boolean } {
  const today = getLocalDateKey(now);
  const yesterday = getYesterdayKey(today);

  const isSameDay = stats.date === today;
  const baseAnswered = isSameDay ? stats.answered : 0;
  const baseCorrect = isSameDay ? stats.correct : 0;

  let nextStreak = stats.streakDays;
  if (stats.lastStudyDate !== today) {
    nextStreak = stats.lastStudyDate === yesterday ? stats.streakDays + 1 : 1;
  }

  const nextAnswered = baseAnswered + 1;
  const nextCorrect = baseCorrect + (isCorrect ? 1 : 0);
  const justReachedDailyGoal = baseAnswered < stats.dailyGoal && nextAnswered >= stats.dailyGoal;

  const nextStats: DailyStats = {
    date: today,
    answered: nextAnswered,
    correct: nextCorrect,
    streakDays: nextStreak,
    lastStudyDate: today,
    dailyGoal: stats.dailyGoal,
    bestCombo: Math.max(stats.bestCombo, combo),
  };

  return { nextStats, justReachedDailyGoal };
}

export function loadMasteredPoints(): Record<string, boolean> {
  return safeReadJson<Record<string, boolean>>(STORAGE_KEYS.MASTERED_POINTS, {});
}

export function saveMasteredPoints(points: Record<string, boolean>): void {
  safeWriteJson(STORAGE_KEYS.MASTERED_POINTS, points);
}

export function loadSoundEnabled(): boolean {
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.SOUND_ENABLED);
    if (raw === 'false') return false;
  } catch {
    // ignore
  }
  return true;
}

export function saveSoundEnabled(enabled: boolean): void {
  safeSetString(STORAGE_KEYS.SOUND_ENABLED, enabled ? 'true' : 'false');
}

export function loadDedupeEnabled(): boolean {
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.DEDUPE_ENABLED);
    if (raw === 'false') return false;
  } catch {
    // ignore
  }
  return true;
}

export function saveDedupeEnabled(enabled: boolean): void {
  safeSetString(STORAGE_KEYS.DEDUPE_ENABLED, enabled ? 'true' : 'false');
}

export function loadAutoAdvance(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEYS.AUTO_ADVANCE) === 'true';
  } catch {
    return false;
  }
}

export function saveAutoAdvance(enabled: boolean): void {
  safeSetString(STORAGE_KEYS.AUTO_ADVANCE, enabled ? 'true' : 'false');
}

export function loadSectionCursors(): Record<string, string> {
  return safeReadJson<Record<string, string>>(STORAGE_KEYS.SECTION_CURSORS, {});
}

export function saveSectionCursors(cursors: Record<string, string>): void {
  safeWriteJson(STORAGE_KEYS.SECTION_CURSORS, cursors);
}

export function loadSideIslandOpen(): boolean {
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.SIDE_ISLAND);
    if (raw === 'false') return false;
  } catch {
    // ignore
  }
  return true;
}

export function saveSideIslandOpen(open: boolean): void {
  safeSetString(STORAGE_KEYS.SIDE_ISLAND, open ? 'true' : 'false');
}

export function loadZenMode(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEYS.ZEN_MODE) === 'true';
  } catch {
    return false;
  }
}

export function saveZenMode(enabled: boolean): void {
  safeSetString(STORAGE_KEYS.ZEN_MODE, enabled ? 'true' : 'false');
}

export function loadFontScale(): FontScale {
  try {
    const val = localStorage.getItem(STORAGE_KEYS.FONT_SCALE);
    if (val === 'normal' || val === 'large' || val === 'xlarge') {
      return val;
    }
  } catch {
    // ignore
  }
  return 'normal';
}

export function saveFontScale(scale: FontScale): void {
  safeSetString(STORAGE_KEYS.FONT_SCALE, scale);
}

export function loadScratchpad(): string {
  try {
    return localStorage.getItem(STORAGE_KEYS.SCRATCHPAD) ?? '';
  } catch {
    return '';
  }
}

export function saveScratchpad(text: string): void {
  safeSetString(STORAGE_KEYS.SCRATCHPAD, text);
}

export function loadVaultKey(): string | null {
  try {
    const val = localStorage.getItem(STORAGE_KEYS.VAULT_KEY);
    return val && val.length > 0 ? val : null;
  } catch {
    return null;
  }
}

export function saveVaultKey(keyB64: string): void {
  safeSetString(STORAGE_KEYS.VAULT_KEY, keyB64);
}

export function clearVaultKey(): void {
  try {
    localStorage.removeItem(STORAGE_KEYS.VAULT_KEY);
  } catch {
    // ignore
  }
}

export function loadOnboardingSeen(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEYS.ONBOARDING_SEEN) === '1';
  } catch {
    return false;
  }
}

export function saveOnboardingSeen(seen: boolean): void {
  safeSetString(STORAGE_KEYS.ONBOARDING_SEEN, seen ? '1' : '0');
}

export function loadQuestionVotes(): Record<string, QuestionVote> {
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.QUESTION_VOTES);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== 'object') return {};
    const out: Record<string, QuestionVote> = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (v === 'gem' || v === 'trash') {
        out[k] = v;
      }
    }
    return out;
  } catch {
    return {};
  }
}

export function saveQuestionVotes(votes: Record<string, QuestionVote>): void {
  safeWriteJson(STORAGE_KEYS.QUESTION_VOTES, votes);
}

export function loadSkipLowValue(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEYS.SKIP_LOW_VALUE) === 'true';
  } catch {
    return false;
  }
}

export function saveSkipLowValue(enabled: boolean): void {
  safeSetString(STORAGE_KEYS.SKIP_LOW_VALUE, enabled ? 'true' : 'false');
}

export function loadWrongBookMode(): WrongBookMode {
  try {
    const val = localStorage.getItem(STORAGE_KEYS.WRONG_BOOK_MODE);
    if (val === 'spaced' || val === 'manual') return val;
  } catch {
    // ignore
  }
  return 'spaced';
}

export function saveWrongBookMode(mode: WrongBookMode): void {
  safeSetString(STORAGE_KEYS.WRONG_BOOK_MODE, mode);
}

export function loadCommunityPromptSeen(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEYS.COMMUNITY_PROMPT_SEEN) === '1';
  } catch {
    return false;
  }
}

export function saveCommunityPromptSeen(seen: boolean): void {
  safeSetString(STORAGE_KEYS.COMMUNITY_PROMPT_SEEN, seen ? '1' : '0');
}

export function loadMockPriorityMode(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEYS.MOCK_PRIORITY_MODE) !== 'false';
  } catch {
    return true;
  }
}

export function saveMockPriorityMode(enabled: boolean): void {
  safeSetString(STORAGE_KEYS.MOCK_PRIORITY_MODE, enabled ? 'true' : 'false');
}

export function loadMigrationNoticeSeen(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEYS.MIGRATION_NOTICE_SEEN) === '1';
  } catch {
    return false;
  }
}

export function saveMigrationNoticeSeen(seen: boolean): void {
  safeSetString(STORAGE_KEYS.MIGRATION_NOTICE_SEEN, seen ? '1' : '0');
}
