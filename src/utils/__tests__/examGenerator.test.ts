import { describe, expect, it } from 'vitest';
import bundledBankRaw from '../../data/questions.json';
import type { MockExamItemResult, QuestionBank, QuestionRecord } from '../../types';
import {
  apportionByWeight,
  buildChapterBreakdown,
  calculateExamScore,
  generateMockExam,
  gradeMultipleChoice,
  inspectMockPriorityPool,
  isSingleCorrect,
  normalizeStemForDedup,
} from '../examGenerator';

const bank = bundledBankRaw as QuestionBank;

function createSeededRng(seed = 42): () => number {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 0x100000000;
  };
}

describe('apportionByWeight', () => {
  it('allocates exact target total while respecting capacity caps', () => {
    const caps = [
      { id: 'c1', count: 5 },
      { id: 'c2', count: 40 },
      { id: 'c3', count: 55 },
    ];
    const alloc = apportionByWeight(caps, 50);
    const sum = Object.values(alloc).reduce((a, b) => a + b, 0);
    expect(sum).toBe(50);
    expect(alloc.c1).toBeLessThanOrEqual(5);
    expect(alloc.c2).toBeLessThanOrEqual(40);
    expect(alloc.c3).toBeLessThanOrEqual(55);
  });

  it('returns zeros when targetTotal is 0', () => {
    const alloc = apportionByWeight(
      [
        { id: 'a', count: 10 },
        { id: 'b', count: 20 },
      ],
      0,
    );
    expect(alloc).toEqual({ a: 0, b: 0 });
  });

  it('throws when total available questions are less than targetTotal', () => {
    expect(() =>
      apportionByWeight(
        [
          { id: 'a', count: 5 },
          { id: 'b', count: 4 },
        ],
        10,
      ),
    ).toThrow(/可用题量不足/);
  });
});

describe('normalizeStemForDedup', () => {
  it('strips whitespace and CJK/ASCII punctuation consistently', () => {
    const a = '中国式现代化的本质要求是（ ）。';
    const b = '中国式现代化的本质要求是() ';
    expect(normalizeStemForDedup(a)).toBe(normalizeStemForDedup(b));
  });
});

describe('generateMockExam', () => {
  const eligibleSources = [
    'all_dedup',
    ...bank.banks.filter((b) => b.singleCount >= 50 && b.multipleCount >= 10).map((b) => b.id),
  ];

  it.each(eligibleSources)(
    'generates 50 single + 10 multiple with zero duplicates for %s',
    (source) => {
      const exam = generateMockExam(bank, source, createSeededRng(12345));
      expect(exam.questions).toHaveLength(60);

      const singles = exam.questions.slice(0, 50);
      const multiples = exam.questions.slice(50);
      expect(singles.every((q) => q.type === 'single')).toBe(true);
      expect(multiples.every((q) => q.type === 'multiple')).toBe(true);

      const ids = new Set(exam.questions.map((q) => q.id));
      expect(ids.size).toBe(60);

      const stemKeys = new Set(
        exam.questions.map((q) => `${q.type}:${normalizeStemForDedup(q.stem)}`),
      );
      expect(stemKeys.size).toBe(60);
    },
  );

  it('is deterministic given identical PRNG seed', () => {
    const first = generateMockExam(bank, 'all_dedup', createSeededRng(999));
    const second = generateMockExam(bank, 'all_dedup', createSeededRng(999));
    expect(first.questions.map((q) => q.id)).toEqual(second.questions.map((q) => q.id));
  });
});

describe('grading & scoring', () => {
  it('grades multiple choice statuses accurately', () => {
    expect(gradeMultipleChoice(['A', 'B', 'C'], ['A', 'B', 'C'])).toMatchObject({
      isCorrect: true,
      status: 'correct',
      missingKeys: [],
      wrongKeys: [],
    });

    expect(gradeMultipleChoice(['A', 'B'], ['A', 'B', 'C'])).toMatchObject({
      isCorrect: false,
      status: 'missed',
      missingKeys: ['C'],
      wrongKeys: [],
    });

    expect(gradeMultipleChoice(['A', 'B', 'D'], ['A', 'B'])).toMatchObject({
      isCorrect: false,
      status: 'wrong',
      missingKeys: [],
      wrongKeys: ['D'],
    });

    expect(gradeMultipleChoice(['A', 'D'], ['A', 'B', 'C'])).toMatchObject({
      isCorrect: false,
      status: 'missed_and_wrong',
      missingKeys: ['B', 'C'],
      wrongKeys: ['D'],
    });
  });

  it('grades single choice and calculates 100-point score', () => {
    expect(isSingleCorrect('B', ['B'])).toBe(true);
    expect(isSingleCorrect('A', ['B'])).toBe(false);
    expect(isSingleCorrect(undefined, ['B'])).toBe(false);
    expect(calculateExamScore(50, 10)).toBe(100);
    expect(calculateExamScore(40, 6)).toBe(75);
  });

  it('builds chapter breakdown accurately and separates unanswered from wrong', () => {
    const exam = generateMockExam(bank, 'all_dedup', createSeededRng(7));
    const items: MockExamItemResult[] = exam.questions.map((q, idx) => ({
      questionId: q.id,
      userAnswer: idx % 3 === 0 ? q.answer : idx % 3 === 1 ? ['Z'] : [],
      correctAnswer: q.answer,
      isCorrect: idx % 3 === 0,
      flagged: false,
      timeSpentSec: idx % 3 === 2 ? 0 : 10,
    }));
    const stats = buildChapterBreakdown(exam.questions, items, bank.chapters);
    const total = stats.reduce((s, c) => s + c.total, 0);
    const correct = stats.reduce((s, c) => s + c.correct, 0);
    const wrong = stats.reduce((s, c) => s + c.wrong, 0);
    const unanswered = stats.reduce((s, c) => s + (c.unanswered ?? 0), 0);
    expect(total).toBe(60);
    expect(correct).toBe(20);
    expect(wrong).toBe(20);
    expect(unanswered).toBe(20);
  });
});

function makeRecord(questionId: string, overrides: Partial<QuestionRecord> = {}): QuestionRecord {
  return {
    questionId,
    attempts: 1,
    correctCount: 1,
    wrongCount: 0,
    consecutiveCorrect: 1,
    inWrongBook: false,
    bookmarked: false,
    ebbinghausStage: 2,
    nextReviewAt: null,
    lastAttemptAt: 10_000,
    lastWrongAt: null,
    lastResult: 'correct',
    ...overrides,
  };
}

describe('priority mock exam sampling', () => {
  const sizhengSingles = bank.questions.filter(
    (q) => q.bankId === 'sizheng' && q.type === 'single',
  );
  const sizhengMultiples = bank.questions.filter(
    (q) => q.bankId === 'sizheng' && q.type === 'multiple',
  );

  it('inspects unseen/wrong counts and reports shortfall accurately', () => {
    const emptySummary = inspectMockPriorityPool(bank, 'sizheng', {});
    expect(emptySummary.unseenSingle).toBe(sizhengSingles.length);
    expect(emptySummary.unseenMultiple).toBe(sizhengMultiples.length);
    expect(emptySummary.wrongSingle).toBe(0);
    expect(emptySummary.wrongMultiple).toBe(0);
    expect(emptySummary.canBuildFullPriorityExam).toBe(true);

    // Mark all singles mastered except 12 unseen + 8 wrong => 20 priority singles (short by 30)
    const records: Record<string, QuestionRecord> = {};
    sizhengSingles.forEach((q, idx) => {
      if (idx < 12) return;
      if (idx < 20) {
        records[q.id] = makeRecord(q.id, {
          correctCount: 0,
          wrongCount: 1,
          inWrongBook: true,
          lastResult: 'wrong',
        });
      } else {
        records[q.id] = makeRecord(q.id);
      }
    });
    const shortSummary = inspectMockPriorityPool(bank, 'sizheng', records);
    expect(shortSummary.unseenSingle).toBe(12);
    expect(shortSummary.wrongSingle).toBe(8);
    expect(shortSummary.prioritySingle).toBe(20);
    expect(shortSummary.singleShortfall).toBe(30);
    expect(shortSummary.multipleShortfall).toBe(0);
    expect(shortSummary.canBuildFullPriorityExam).toBe(false);
  });

  it('picks 60 unseen questions for brand-new users', () => {
    const exam = generateMockExam(bank, 'sizheng', createSeededRng(101), {
      enabled: true,
      records: {},
    });
    expect(exam.questions).toHaveLength(60);
    expect(exam.composition).toEqual({
      unseenCount: 60,
      wrongCount: 0,
      masteredCount: 0,
      singleUnseen: 50,
      singleWrong: 0,
      singleMastered: 0,
      multipleUnseen: 10,
      multipleWrong: 0,
      multipleMastered: 0,
      priorityShortfall: false,
    });
  });

  it('balances active wrong (~25%) and unseen (~75%) when both are abundant', () => {
    const records: Record<string, QuestionRecord> = {};
    sizhengSingles.slice(0, 25).forEach((q, idx) => {
      records[q.id] = makeRecord(q.id, {
        correctCount: 0,
        wrongCount: 2,
        inWrongBook: true,
        lastResult: 'wrong',
        lastAttemptAt: 1000 + idx,
        nextReviewAt: 1000,
      });
    });
    sizhengMultiples.slice(0, 8).forEach((q, idx) => {
      records[q.id] = makeRecord(q.id, {
        correctCount: 0,
        wrongCount: 1,
        inWrongBook: true,
        lastResult: 'wrong',
        lastAttemptAt: 1000 + idx,
        nextReviewAt: 1000,
      });
    });

    const exam = generateMockExam(bank, 'sizheng', createSeededRng(202), {
      enabled: true,
      records,
      nowTs: 100_000,
    });
    expect(exam.composition?.singleWrong).toBe(13);
    expect(exam.composition?.singleUnseen).toBe(37);
    expect(exam.composition?.singleMastered).toBe(0);
    expect(exam.composition?.multipleWrong).toBe(3);
    expect(exam.composition?.multipleUnseen).toBe(7);
    expect(exam.composition?.multipleMastered).toBe(0);
    expect(exam.composition?.priorityShortfall).toBe(false);
  });

  it('spills across chapters to avoid mastered items and respects recent cooldown on backfill', () => {
    // Only leave ch1 unseen for singles (50+), mark all other chapters mastered with varying ages
    const records: Record<string, QuestionRecord> = {};
    const ch1Singles = sizhengSingles.filter((q) => q.chapterId === 'ch1');
    const keepUnseenIds = new Set(ch1Singles.slice(0, 55).map((q) => q.id));
    sizhengSingles.forEach((q) => {
      if (!keepUnseenIds.has(q.id)) {
        records[q.id] = makeRecord(q.id, { lastAttemptAt: 50_000 });
      }
    });

    const spilloverExam = generateMockExam(bank, 'sizheng', createSeededRng(303), {
      enabled: true,
      records,
    });
    expect(spilloverExam.composition?.singleUnseen).toBe(50);
    expect(spilloverExam.composition?.singleMastered).toBe(0);

    // Exhaust all unseen & wrong singles so mastered backfill triggers with recent cooldown + LRP
    const allDoneRecords: Record<string, QuestionRecord> = {};
    const oldestIds = new Set(sizhengSingles.slice(0, 40).map((q) => q.id));
    const recentIds = new Set(sizhengSingles.slice(40, 90).map((q) => q.id));
    const hour = 60 * 60 * 1000;
    sizhengSingles.forEach((q) => {
      const lastAttemptAt = oldestIds.has(q.id)
        ? 1 * hour
        : recentIds.has(q.id)
          ? 2 * hour
          : 20 * hour;
      allDoneRecords[q.id] = makeRecord(q.id, { lastAttemptAt });
    });

    const backfillExam = generateMockExam(bank, 'sizheng', createSeededRng(404), {
      enabled: true,
      records: allDoneRecords,
      recentQuestionIds: recentIds,
    });
    expect(backfillExam.composition?.singleMastered).toBe(50);
    expect(backfillExam.composition?.priorityShortfall).toBe(true);

    const pickedSingleIds = new Set(backfillExam.questions.slice(0, 50).map((q) => q.id));
    // Within chapters containing oldest non-recent items, all picked slots prefer oldest (1h) over newer (20h)
    const pickedCh1 = backfillExam.questions.slice(0, 50).filter((q) => q.chapterId === 'ch1');
    expect(pickedCh1.length).toBeGreaterThan(0);
    for (const q of pickedCh1) {
      expect(oldestIds.has(q.id)).toBe(true);
    }
    // Zero overlap with recentIds since 500+ non-recent mastered items exist
    for (const recId of recentIds) {
      expect(pickedSingleIds.has(recId)).toBe(false);
    }
  });
});
