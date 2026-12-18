import { describe, expect, it } from 'vitest';
import bundledBankRaw from '../../data/questions.json';
import type { MockExamItemResult, QuestionBank } from '../../types';
import {
  apportionByWeight,
  buildChapterBreakdown,
  calculateExamScore,
  generateMockExam,
  gradeMultipleChoice,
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

  it('builds chapter breakdown accurately', () => {
    const exam = generateMockExam(bank, 'all_dedup', createSeededRng(7));
    const items: MockExamItemResult[] = exam.questions.map((q, idx) => ({
      questionId: q.id,
      userAnswer: idx % 2 === 0 ? q.answer : [],
      correctAnswer: q.answer,
      isCorrect: idx % 2 === 0,
      flagged: false,
      timeSpentSec: 10,
    }));
    const stats = buildChapterBreakdown(exam.questions, items, bank.chapters);
    const total = stats.reduce((s, c) => s + c.total, 0);
    const correct = stats.reduce((s, c) => s + c.correct, 0);
    const wrong = stats.reduce((s, c) => s + c.wrong, 0);
    expect(total).toBe(60);
    expect(correct).toBe(30);
    expect(wrong).toBe(30);
  });
});
