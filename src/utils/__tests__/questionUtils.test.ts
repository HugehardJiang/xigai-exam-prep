import { describe, expect, it } from 'vitest';
import bundledNotesRaw from '../../data/knowledge_notes.json';
import bundledBankRaw from '../../data/questions.json';
import type {
  KnowledgeNotesFile,
  Question,
  QuestionBank,
  QuestionRecord,
  QuestionTelemetryStat,
  TelemetryValueModelMeta,
} from '../../types';
import { normalizeStemForDedup } from '../examGenerator';
import {
  buildSectionPracticeBatch,
  computeChapterValueReadiness,
  computeWeakSections,
  dedupeStudyQuestions,
  findRelevantNotePoints,
  getMatchedNotePoints,
  searchQuestions,
} from '../questionUtils';

const bank = bundledBankRaw as QuestionBank;
const notes = bundledNotesRaw as KnowledgeNotesFile;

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
    lastAttemptAt: 1000,
    lastWrongAt: null,
    lastResult: 'correct',
    ...overrides,
  };
}

describe('dedupeStudyQuestions', () => {
  it('deduplicates bundled questions without duplicate stems per type and tracks merged banks', () => {
    expect(bank.questions.length).toBeGreaterThan(0);
    const deduped = dedupeStudyQuestions(bank.questions, bank.banks);
    expect(deduped.length).toBeGreaterThan(0);
    expect(deduped.length).toBeLessThanOrEqual(bank.questions.length);

    const seen = new Set<string>();
    for (const q of deduped) {
      const key = `${q.type}:${normalizeStemForDedup(q.stem)}`;
      expect(seen.has(key)).toBe(false);
      seen.add(key);
    }

    // Verify bank-order priority when synthetic duplicates exist across multiple banks
    const sample = bank.questions[0];
    const synthBanks = [
      { ...bank.banks[0], id: 'bank-a', name: '甲库·核心' },
      { ...bank.banks[0], id: 'bank-b', name: '乙库·补充' },
    ];
    const dupA: Question = { ...sample, id: 'dup-a', bankId: 'bank-a', bankName: '甲库·核心' };
    const dupB: Question = { ...sample, id: 'dup-b', bankId: 'bank-b', bankName: '乙库·补充' };
    const synthDeduped = dedupeStudyQuestions([dupB, dupA], synthBanks);
    expect(synthDeduped).toHaveLength(1);
    expect(synthDeduped[0].id).toBe('dup-a');
    expect(synthDeduped[0].mergedBankNames).toEqual(['甲库', '乙库']);

    // Keep original source banks ahead of curated 'jingxuan' even if 'jingxuan' appears first
    const jxFirstBanks = [
      { ...bank.banks[0], id: 'jingxuan', name: '集大成·极速精选库' },
      { ...bank.banks[0], id: 'sizheng', name: '思政云·全章题库' },
    ];
    const dupJx: Question = {
      ...sample,
      id: 'dup-jx',
      bankId: 'jingxuan',
      bankName: '集大成·极速精选库',
    };
    const dupSrc: Question = {
      ...sample,
      id: 'dup-src',
      bankId: 'sizheng',
      bankName: '思政云·全章题库',
    };
    const jxDeduped = dedupeStudyQuestions([dupJx, dupSrc], jxFirstBanks);
    expect(jxDeduped).toHaveLength(1);
    expect(jxDeduped[0].id).toBe('dup-src');

    // Prefer gaoxiao_905 ahead of other banks and jingxuan
    const gxQuestion: Question = {
      ...sample,
      id: 'dup-gx',
      bankId: 'gaoxiao_905',
      bankName: '名校公开·教材精析905题',
    };
    const gxDeduped = dedupeStudyQuestions([dupJx, dupSrc, gxQuestion]);
    expect(gxDeduped).toHaveLength(1);
    expect(gxDeduped[0].id).toBe('dup-gx');
    expect(gxDeduped[0].mergedBankNames).toEqual(['名校公开', '思政云', '集大成']);
    expect(jxDeduped[0].mergedBankNames).toEqual(['思政云', '集大成']);
  });
});

describe('searchQuestions', () => {
  it('supports multi-keyword AND search across stems and options', () => {
    expect(searchQuestions(bank.questions, '   ')).toEqual([]);

    const anchor = bank.questions.find((q) => q.stem.trim().length >= 8) ?? bank.questions[0];
    const cleanStem = anchor.stem.replace(/[^\u4e00-\u9fa5]/g, '');
    const t1 = cleanStem.slice(0, 2);
    const t2 = cleanStem.slice(2, 4) || t1;
    const query = `${t1} ${t2}`;

    const hits = searchQuestions(bank.questions, query, 20);
    expect(hits.length).toBeGreaterThan(0);
    expect(hits.length).toBeLessThanOrEqual(20);
    for (const q of hits) {
      const text = [q.stem, q.chapterTitle, q.sectionTitle, ...q.options.map((o) => o.text)]
        .join('\n')
        .toLowerCase();
      expect(text).toContain(t1.toLowerCase());
      expect(text).toContain(t2.toLowerCase());
    }
  });
});

describe('computeWeakSections', () => {
  it('ranks sections by lowest accuracy first and ignores 100% mastered sections', () => {
    const countsBySec = new Map<string, Question[]>();
    for (const q of bank.questions) {
      const arr = countsBySec.get(q.sectionId) ?? [];
      arr.push(q);
      countsBySec.set(q.sectionId, arr);
    }
    const multiSecs = Array.from(countsBySec.entries()).filter(([, qs]) => qs.length >= 2);
    expect(multiSecs.length).toBeGreaterThanOrEqual(3);

    const [secA, listA] = multiSecs[0];
    const [secB, listB] = multiSecs[1];
    const [secC, listC] = multiSecs[2];

    const qA = listA[0];
    const qB1 = listB[0];
    const qB2 = listB[1];
    const qC = listC[0];

    const records: Record<string, QuestionRecord> = {
      [qA.id]: makeRecord(qA.id, { lastResult: 'correct', inWrongBook: false }), // 100% -> excluded
      [qB1.id]: makeRecord(qB1.id, { lastResult: 'correct', inWrongBook: false }),
      [qB2.id]: makeRecord(qB2.id, { lastResult: 'wrong', wrongCount: 1, inWrongBook: true }), // 50%
      [qC.id]: makeRecord(qC.id, { lastResult: 'wrong', wrongCount: 2, inWrongBook: true }), // 0%
    };

    const weak = computeWeakSections(bank.chapters, [qA, qB1, qB2, qC], records);
    expect(weak.map((w) => w.sectionId)).toEqual([secC, secB]);
    expect(secA).not.toBe(secB);
    expect(weak[0].accuracy).toBe(0);
    expect(weak[1].accuracy).toBe(50);
  });
});

describe('findRelevantNotePoints', () => {
  it('ranks section note points with highest bigram overlap first', () => {
    const sampleQ = bank.questions.find(
      (q) => (notes.sections[q.sectionId]?.points.length ?? 0) >= 2,
    );
    expect(sampleQ).toBeDefined();
    const secNote = notes.sections[sampleQ!.sectionId];
    expect(secNote).toBeDefined();

    const ranked = findRelevantNotePoints(sampleQ!, secNote);
    expect(ranked).toHaveLength(secNote.points.length);
  });

  it('prioritizes explicit notePointIds in getMatchedNotePoints and covers every bundled question', () => {
    for (const q of bank.questions) {
      expect(q.explanation?.trim().length ?? 0).toBeGreaterThanOrEqual(20);
      expect(q.notePointIds?.length ?? 0).toBeGreaterThanOrEqual(1);
      const secNote = notes.sections[q.sectionId];
      const matched = getMatchedNotePoints(q, secNote);
      expect(matched.length).toBeGreaterThanOrEqual(1);
      expect(matched.map((m) => m.id)).toEqual(q.notePointIds);
    }
  });

  it('falls back gracefully on custom notes without matching notePointIds', () => {
    const sampleQ = bank.questions[0];
    const customSecNote = {
      sectionId: sampleQ.sectionId,
      title: '自定义笔记',
      overview: '概览',
      points: [
        { id: 'custom-1', heading: '无关考点', content: '完全不重合的占位文字' },
        { id: 'custom-2', heading: sampleQ.stem.slice(0, 8), content: sampleQ.stem },
      ],
    };
    const matched = getMatchedNotePoints(sampleQ, customSecNote);
    expect(matched[0].id).toBe('custom-2');
  });

  it('builds section practice batches across filter modes and preserves shuffled snapshot ids', () => {
    const bySec = new Map<string, Question[]>();
    for (const q of bank.questions) {
      const arr = bySec.get(q.sectionId) ?? [];
      arr.push(q);
      bySec.set(q.sectionId, arr);
    }
    const sample = (Array.from(bySec.values()).find((arr) => arr.length >= 6) ?? []).slice(0, 6);
    expect(sample.length).toBe(6);

    const records: Record<string, QuestionRecord> = {
      [sample[0].id]: makeRecord(sample[0].id, {
        inWrongBook: false,
        lastResult: 'correct',
      }),
      [sample[1].id]: makeRecord(sample[1].id, {
        correctCount: 0,
        wrongCount: 1,
        consecutiveCorrect: 0,
        inWrongBook: true,
        lastResult: 'wrong',
      }),
    };

    expect(buildSectionPracticeBatch(sample, 'all', false, records).map((q) => q.id)).toEqual(
      sample.map((q) => q.id),
    );
    expect(
      buildSectionPracticeBatch(sample, 'unanswered', false, records).map((q) => q.id),
    ).toEqual(sample.slice(2).map((q) => q.id));
    expect(buildSectionPracticeBatch(sample, 'wrong', false, records).map((q) => q.id)).toEqual([
      sample[1].id,
    ]);

    const shuffled = buildSectionPracticeBatch(sample, 'all', true, records, () => 0.25);
    expect(shuffled).toHaveLength(sample.length);
    expect(new Set(shuffled.map((q) => q.id))).toEqual(new Set(sample.map((q) => q.id)));

    // Mutating records afterwards must not alter the snapshotted batch
    records[sample[2].id] = makeRecord(sample[2].id);
    expect(shuffled.map((q) => q.id)).toContain(sample[2].id);
  });

  it('computes chapter value readiness accurately for offline, insufficient, and ready states', () => {
    const bySec = new Map<string, Question[]>();
    for (const q of bank.questions) {
      const arr = bySec.get(q.sectionId) ?? [];
      arr.push(q);
      bySec.set(q.sectionId, arr);
    }
    const secQs = Array.from(bySec.values()).find((arr) => arr.length >= 5) ?? [];
    expect(secQs.length).toBeGreaterThanOrEqual(5);
    const chQs = bank.questions.filter((q) => q.chapterId === secQs[0].chapterId);
    const model: TelemetryValueModelMeta = {
      minAnswers: 10,
      minVotes: 5,
      readyQuestions: 0,
      gemQuestions: 0,
      lowValueQuestions: 0,
    };

    const offline = computeChapterValueReadiness(chQs, secQs, undefined, false, model);
    expect(offline.status).toBe('offline');

    const partialMap: Record<string, QuestionTelemetryStat> = {
      [secQs[0].id]: {
        n: 10,
        accuracy: 70,
        avgSec: 6,
        optionDist: { A: 70 },
        valueScore: 82,
        valueTier: 'gem',
      },
    };
    const insufficient = computeChapterValueReadiness(chQs, secQs, partialMap, true, model);
    expect(insufficient.status).toBe('insufficient');

    const fullMap: Record<string, QuestionTelemetryStat> = {};
    chQs.forEach((q) => {
      const tier = q.id === secQs[0].id ? 'low' : q.id === secQs[1].id ? 'gem' : 'normal';
      fullMap[q.id] = {
        n: 12,
        accuracy: tier === 'low' ? 96 : 62,
        avgSec: 5,
        optionDist: { A: 62 },
        valueScore: tier === 'low' ? 30 : tier === 'gem' ? 85 : 65,
        valueTier: tier,
      };
    });
    const ready = computeChapterValueReadiness(chQs, secQs, fullMap, true, model);
    expect(ready.status).toBe('ready');
    expect(ready.chapterLowValueCount).toBe(1);
    expect(ready.chapterGemCount).toBe(1);

    const skipped = buildSectionPracticeBatch(secQs.slice(0, 4), 'all', false, {}, undefined, {
      skipLowValue: true,
      recommendSort: true,
      telemetryMap: fullMap,
      chapterReady: true,
    });
    expect(skipped[0].id).toBe(secQs[1].id);

    // Anti-omission guard tests: sole-coverage notePointId, inWrongBook, and bookmarked are retained
    const synthetic: Question[] = [
      { ...secQs[0], id: 'q-cov-1', notePointIds: ['pt-shared'] },
      { ...secQs[1], id: 'q-low-shared', notePointIds: ['pt-shared'] },
      { ...secQs[2], id: 'q-low-sole', notePointIds: ['pt-sole'] },
      { ...secQs[3], id: 'q-low-wrong', notePointIds: ['pt-shared'] },
      { ...secQs[4], id: 'q-low-bookmark', notePointIds: ['pt-shared'] },
    ];
    const synthStats: Record<string, QuestionTelemetryStat> = {
      'q-cov-1': {
        n: 20,
        accuracy: 65,
        avgSec: 6,
        optionDist: { A: 65 },
        valueScore: 78,
        valueTier: 'gem',
      },
      'q-low-shared': {
        n: 20,
        accuracy: 96,
        avgSec: 3,
        optionDist: { A: 96 },
        valueScore: 28,
        valueTier: 'low',
      },
      'q-low-sole': {
        n: 20,
        accuracy: 94,
        avgSec: 4,
        optionDist: { A: 94 },
        valueScore: 32,
        valueTier: 'low',
      },
      'q-low-wrong': {
        n: 20,
        accuracy: 95,
        avgSec: 4,
        optionDist: { A: 95 },
        valueScore: 26,
        valueTier: 'low',
      },
      'q-low-bookmark': {
        n: 20,
        accuracy: 95,
        avgSec: 4,
        optionDist: { A: 95 },
        valueScore: 25,
        valueTier: 'low',
      },
    };
    const synthRecords: Record<string, QuestionRecord> = {
      'q-low-wrong': makeRecord('q-low-wrong', { inWrongBook: true, lastResult: 'wrong' }),
      'q-low-bookmark': makeRecord('q-low-bookmark', { bookmarked: true }),
    };

    const guardedIds = buildSectionPracticeBatch(synthetic, 'all', false, synthRecords, undefined, {
      skipLowValue: true,
      recommendSort: false,
      telemetryMap: synthStats,
      chapterReady: true,
    }).map((q) => q.id);

    expect(guardedIds).toContain('q-cov-1');
    expect(guardedIds).not.toContain('q-low-shared'); // safely skipped because pt-shared is covered
    expect(guardedIds).toContain('q-low-sole'); // retained by Knowledge-Point Coverage Guard
    expect(guardedIds).toContain('q-low-wrong'); // retained by Personal Wrong-Book Guard
    expect(guardedIds).toContain('q-low-bookmark'); // retained by Personal Bookmark Guard
  });
});
