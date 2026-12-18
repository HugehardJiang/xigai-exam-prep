import { describe, expect, it } from 'vitest';
import bundledNotesRaw from '../../data/knowledge_notes.json';
import type { KnowledgeNotesFile } from '../../types';
import {
  normalizeClozeSyntax,
  parseClozeSegments,
  parseMarkdownToSectionNote,
  shouldAcceptExternalNotes,
} from '../notesLoader';

const bundled = bundledNotesRaw as KnowledgeNotesFile;

describe('notesLoader', () => {
  it('normalizes ==keyword== syntax to {{keyword}}', () => {
    expect(normalizeClozeSyntax('==实践==是检验==真理==的唯一标准')).toBe(
      '{{实践}}是检验{{真理}}的唯一标准',
    );
  });

  it('splits mixed text and cloze tokens preserving order and keys', () => {
    const segments = parseClozeSegments('p1', '核心在于{{人民群众}}创造了==历史==。');
    expect(segments).toEqual([
      { type: 'text', value: '核心在于', key: 'p1-t-0' },
      { type: 'cloze', value: '人民群众', key: 'p1-c-0' },
      { type: 'text', value: '创造了', key: 'p1-t-12' },
      { type: 'cloze', value: '历史', key: 'p1-c-1' },
      { type: 'text', value: '。', key: 'p1-t-21' },
    ]);
  });

  it('parses structured markdown notes with overview, headings, and mnemonics', () => {
    const md = [
      '# 第一节 认识与实践',
      '',
      '> 导语：把握实践在认识中的决定作用。',
      '',
      '## 实践决定认识',
      '实践是认识的{{来源}}和动力。',
      '',
      '## 真理的绝对性与相对性',
      '任何真理都是==绝对性==与==相对性==的统一。',
      '',
      '> 口诀：来源动力标准目的',
    ].join('\n');

    const note = parseMarkdownToSectionNote(md, 'ch2-s1', '默认标题');
    expect(note.title).toBe('第一节 认识与实践');
    expect(note.overview).toBe('把握实践在认识中的决定作用。');
    expect(note.points).toHaveLength(2);
    expect(note.points[0].heading).toBe('实践决定认识');
    expect(note.points[1].content).toContain('{{绝对性}}');
    expect(note.mnemonics).toEqual(['来源动力标准目的']);
  });

  it('rejects stale or incomplete external notes and accepts same/newer versions', () => {
    const clonedSections = structuredClone(bundled.sections);
    clonedSections['ch0-s1'].overview = '已热更新的导语';

    // Identical content -> false (skip redundant re-render)
    expect(shouldAcceptExternalNotes(bundled, bundled)).toBe(false);

    // Older version (e.g. 0.9 or missing) -> false (prevent stale proxy downgrade)
    expect(
      shouldAcceptExternalNotes({ meta: { version: '0.9' }, sections: clonedSections }, bundled),
    ).toBe(false);
    expect(shouldAcceptExternalNotes({ sections: clonedSections }, bundled)).toBe(false);

    // Incomplete sections -> false
    const partial = structuredClone(clonedSections);
    delete partial['ch0-s1'];
    expect(
      shouldAcceptExternalNotes({ meta: { version: '99.0' }, sections: partial }, bundled),
    ).toBe(false);

    // Same or newer version with updated content -> true
    const currentVersion = bundled.meta?.version ?? '1.0';
    expect(
      shouldAcceptExternalNotes(
        { meta: { version: currentVersion }, sections: clonedSections },
        bundled,
      ),
    ).toBe(true);
    expect(
      shouldAcceptExternalNotes({ meta: { version: '99.0' }, sections: clonedSections }, bundled),
    ).toBe(true);
  });
});
