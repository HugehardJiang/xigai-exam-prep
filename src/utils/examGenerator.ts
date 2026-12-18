import type {
  BankId,
  BankMeta,
  ChapterMeta,
  MockExamChapterStat,
  MockExamItemResult,
  Question,
  QuestionBank,
} from '../types';

export const MOCK_SINGLE_TARGET = 50;
export const MOCK_MULTIPLE_TARGET = 10;
export const MOCK_DURATION_SECONDS = 30 * 60; // 30:00
export const SINGLE_PACE_LIMIT_SECONDS = 24;

export type MockExamSource = 'all_dedup' | BankId;

export function shuffleArray<T>(items: readonly T[], rng: () => number = Math.random): T[] {
  const arr = [...items];
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

/**
 * Hamilton (largest remainder) apportionment respecting per-chapter capacity caps.
 */
export function apportionByWeight(
  capacities: { id: string; count: number }[],
  targetTotal: number,
): Record<string, number> {
  const totalAvailable = capacities.reduce((sum, item) => sum + item.count, 0);
  if (totalAvailable < targetTotal) {
    throw new Error(`可用题量不足: 需要 ${targetTotal} 题，实际仅 ${totalAvailable} 题`);
  }

  const allocations: Record<string, number> = {};
  if (targetTotal === 0) {
    for (const item of capacities) allocations[item.id] = 0;
    return allocations;
  }

  const remainders: { id: string; remainder: number; capacity: number }[] = [];
  let allocated = 0;

  for (const item of capacities) {
    const exact = (item.count / totalAvailable) * targetTotal;
    const floored = Math.min(item.count, Math.floor(exact));
    allocations[item.id] = floored;
    allocated += floored;
    remainders.push({
      id: item.id,
      remainder: exact - floored,
      capacity: item.count,
    });
  }

  remainders.sort((a, b) => b.remainder - a.remainder);

  let remaining = targetTotal - allocated;
  let guard = 0;
  while (remaining > 0 && guard < capacities.length * 4) {
    let progressed = false;
    for (const r of remainders) {
      if (remaining === 0) break;
      if (allocations[r.id] < r.capacity) {
        allocations[r.id] += 1;
        remaining -= 1;
        progressed = true;
      }
    }
    if (!progressed) break;
    guard += 1;
  }

  return allocations;
}

export function normalizeStemForDedup(stem: string): string {
  return stem.replace(/[\s（）()，。,.、：:？?！!“”"']/g, '');
}

export function buildBankPriorityMap(banks?: readonly BankMeta[]): Record<string, number> {
  const priority: Record<string, number> = {};
  if (banks) {
    banks.forEach((b, idx) => {
      priority[b.id] = idx;
    });
  }
  return priority;
}

export function selectMockPool(
  questions: readonly Question[],
  source: MockExamSource,
  banks?: readonly BankMeta[],
): Question[] {
  if (source !== 'all_dedup') {
    return questions.filter(
      (q) => q.bankId === source && (q.type === 'single' || q.type === 'multiple'),
    );
  }

  // Merge all banks (single + multiple) and deduplicate by normalized stem + type
  const priority = buildBankPriorityMap(banks);
  const ordered = banks
    ? [...questions]
        .filter((q) => q.type === 'single' || q.type === 'multiple')
        .sort(
          (a, b) =>
            (priority[a.bankId] ?? Number.MAX_SAFE_INTEGER) -
            (priority[b.bankId] ?? Number.MAX_SAFE_INTEGER),
        )
    : questions.filter((q) => q.type === 'single' || q.type === 'multiple');

  const seen = new Set<string>();
  const deduped: Question[] = [];
  for (const q of ordered) {
    const key = `${q.type}:${normalizeStemForDedup(q.stem)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    deduped.push(q);
  }
  return deduped;
}

export interface GeneratedMockExam {
  questions: Question[]; // 50 single followed by 10 multiple
  poolSize: { single: number; multiple: number };
  singleQuotaByChapter: { chapterId: string; chapterTitle: string; count: number }[];
  multipleQuotaByChapter: { chapterId: string; chapterTitle: string; count: number }[];
}

/**
 * Stratified chapter-weighted random sampling:
 * 50 single-choice + 10 multiple-choice = 60 questions, zero duplicates.
 */
export function generateMockExam(
  bank: Pick<QuestionBank, 'chapters' | 'questions'> & Partial<Pick<QuestionBank, 'banks'>>,
  source: MockExamSource = 'all_dedup',
  rng: () => number = Math.random,
): GeneratedMockExam {
  const pool = selectMockPool(bank.questions, source, bank.banks);
  const singlesByChapter = new Map<string, Question[]>();
  const multiplesByChapter = new Map<string, Question[]>();

  for (const ch of bank.chapters) {
    singlesByChapter.set(ch.id, []);
    multiplesByChapter.set(ch.id, []);
  }

  let totalSingle = 0;
  let totalMulti = 0;
  for (const q of pool) {
    if (q.type === 'single') {
      singlesByChapter.get(q.chapterId)?.push(q);
      totalSingle += 1;
    } else if (q.type === 'multiple') {
      multiplesByChapter.get(q.chapterId)?.push(q);
      totalMulti += 1;
    }
  }

  const singleCaps = bank.chapters.map((ch) => ({
    id: ch.id,
    count: singlesByChapter.get(ch.id)?.length ?? 0,
  }));
  const multiCaps = bank.chapters.map((ch) => ({
    id: ch.id,
    count: multiplesByChapter.get(ch.id)?.length ?? 0,
  }));

  const singleQuota = apportionByWeight(singleCaps, MOCK_SINGLE_TARGET);
  const multiQuota = apportionByWeight(multiCaps, MOCK_MULTIPLE_TARGET);

  const pickedSingles: Question[] = [];
  const pickedMultiples: Question[] = [];

  for (const ch of bank.chapters) {
    const sNeed = singleQuota[ch.id] ?? 0;
    const mNeed = multiQuota[ch.id] ?? 0;
    if (sNeed > 0) {
      const chPool = shuffleArray(singlesByChapter.get(ch.id) ?? [], rng);
      pickedSingles.push(...chPool.slice(0, sNeed));
    }
    if (mNeed > 0) {
      const chPool = shuffleArray(multiplesByChapter.get(ch.id) ?? [], rng);
      pickedMultiples.push(...chPool.slice(0, mNeed));
    }
  }

  const orderedQuestions = [
    ...shuffleArray(pickedSingles, rng),
    ...shuffleArray(pickedMultiples, rng),
  ];

  return {
    questions: orderedQuestions,
    poolSize: { single: totalSingle, multiple: totalMulti },
    singleQuotaByChapter: bank.chapters.map((ch) => ({
      chapterId: ch.id,
      chapterTitle: ch.title,
      count: singleQuota[ch.id] ?? 0,
    })),
    multipleQuotaByChapter: bank.chapters.map((ch) => ({
      chapterId: ch.id,
      chapterTitle: ch.title,
      count: multiQuota[ch.id] ?? 0,
    })),
  };
}

export type MultipleChoiceStatus = 'correct' | 'missed' | 'wrong' | 'missed_and_wrong';

export interface MultipleGradeResult {
  isCorrect: boolean;
  status: MultipleChoiceStatus;
  matchedKeys: string[];
  missingKeys: string[];
  wrongKeys: string[];
}

export function gradeMultipleChoice(
  selectedKeys: readonly string[],
  answerKeys: readonly string[],
): MultipleGradeResult {
  const selectedSet = new Set(selectedKeys);
  const answerSet = new Set(answerKeys);

  const matchedKeys = answerKeys.filter((k) => selectedSet.has(k));
  const missingKeys = answerKeys.filter((k) => !selectedSet.has(k));
  const wrongKeys = selectedKeys.filter((k) => !answerSet.has(k));

  const isCorrect = missingKeys.length === 0 && wrongKeys.length === 0;
  let status: MultipleChoiceStatus = 'correct';
  if (!isCorrect) {
    if (wrongKeys.length > 0 && missingKeys.length > 0) {
      status = 'missed_and_wrong';
    } else if (wrongKeys.length > 0) {
      status = 'wrong';
    } else {
      status = 'missed';
    }
  }

  return {
    isCorrect,
    status,
    matchedKeys,
    missingKeys,
    wrongKeys,
  };
}

export function isSingleCorrect(
  selectedKey: string | undefined,
  answerKeys: readonly string[],
): boolean {
  if (!selectedKey || answerKeys.length !== 1) return false;
  return selectedKey === answerKeys[0];
}

export function calculateExamScore(singleCorrect: number, multipleCorrect: number): number {
  return Number((singleCorrect * 1.5 + multipleCorrect * 2.5).toFixed(1));
}

export function buildChapterBreakdown(
  questions: readonly Question[],
  items: readonly MockExamItemResult[],
  chapters: readonly ChapterMeta[],
): MockExamChapterStat[] {
  const itemById = new Map(items.map((it) => [it.questionId, it]));
  const map = new Map<string, MockExamChapterStat>();

  for (const ch of chapters) {
    map.set(ch.id, {
      chapterId: ch.id,
      chapterTitle: ch.index === 0 ? '导论' : ch.title,
      total: 0,
      correct: 0,
      wrong: 0,
    });
  }

  for (const q of questions) {
    const stat = map.get(q.chapterId);
    if (!stat) continue;
    const res = itemById.get(q.id);
    stat.total += 1;
    if (res?.isCorrect) {
      stat.correct += 1;
    } else {
      stat.wrong += 1;
    }
  }

  return Array.from(map.values()).filter((s) => s.total > 0);
}
