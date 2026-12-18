import { describe, expect, it } from 'vitest';
import { VAULT_ENABLED } from '../../config/features';
import vaultEncRaw from '../../data/vault.enc.json';
import type { VaultEnvelope, VaultPayload } from '../../types/vault';
import {
  VaultAuthError,
  decryptVaultWithPasscode,
  decryptVaultWithRawKey,
  encryptVaultForTest,
} from '../vaultCrypto';

const SAMPLE_PAYLOAD: VaultPayload = {
  version: 1,
  generatedAt: '2026-01-01T00:00:00Z',
  guide: {
    title: '使用指南',
    blocks: [{ heading: '资料', lines: ['全面版：复习知识点'] }],
  },
  comprehensive: [
    {
      id: 'comp-ch-1',
      title: '导论',
      sections: [
        {
          id: 'comp-ch-1-sec-1',
          title: '核心内容',
          paragraphs: [
            [
              { t: '马克思主义是关于' },
              { t: '无产阶级和人类解放', k: 'b' },
              { t: '的科学。' },
              { t: '考前必看', k: 'g' },
            ],
          ],
        },
      ],
    },
  ],
  predicted: [
    {
      id: 'pred-ch-1',
      title: '绪论',
      items: [
        {
          id: 'pred-ch-1-item-1',
          number: 1,
          title: '什么是马克思主义',
          tips: ['单选重点'],
          paragraphs: [[{ t: '马克思主义哲学、政治经济学和科学社会主义。' }]],
        },
      ],
    },
  ],
  sprint: [
    {
      id: 'sprint-ch-1',
      title: '第一章',
      mappingNote: '对应教材「导论」',
      points: [{ id: 'sprint-ch-1-pt-1', title: '重点 1', lines: ['科学性与革命性的统一'] }],
    },
  ],
  predictedQuestions: [
    {
      id: 'vault-pred-test-1',
      bankId: 'vault_pred',
      bankName: '冲刺押题库',
      chapterId: 'pred-ch-1',
      chapterTitle: '绪论',
      sectionId: 'pred-ch-1-item-1',
      sectionTitle: '1. 什么是马克思主义',
      sourceItemId: 'pred-ch-1-item-1',
      examTip: '测试提示',
      type: 'single',
      number: 1,
      stem: '测试题干',
      options: [
        { key: 'A', text: '选项A' },
        { key: 'B', text: '选项B' },
      ],
      answer: ['A'],
      answerStr: 'A',
      explanation: '测试解析',
    },
  ],
  sprintQuestions: [
    {
      id: 'vault-sprint-test-1',
      bankId: 'vault_sprint',
      bankName: '冲刺速成库',
      chapterId: 'sprint-ch-1',
      chapterTitle: '第一章',
      sectionId: 'sprint-ch-1-pt-1',
      sectionTitle: '重点 1',
      sourceItemId: 'sprint-ch-1-pt-1',
      type: 'single',
      number: 1,
      stem: '速成测试题干',
      options: [
        { key: 'A', text: '选项A' },
        { key: 'B', text: '选项B' },
      ],
      answer: ['B'],
      answerStr: 'B',
      explanation: '测试解析',
    },
  ],
};

describe('vaultCrypto', () => {
  it('round-trips via both Web Crypto and pure-JS fallback', async () => {
    const envelope = await encryptVaultForTest(SAMPLE_PAYLOAD, 'dummy-test-pass-9999', 1200);

    const webRes = await decryptVaultWithPasscode(envelope, 'dummy-test-pass-9999');
    expect(webRes.payload).toEqual(SAMPLE_PAYLOAD);

    const pureRes = await decryptVaultWithPasscode(envelope, 'dummy-test-pass-9999', {
      forcePureJs: true,
    });
    expect(pureRes.payload).toEqual(SAMPLE_PAYLOAD);
    expect(pureRes.rawKeyB64).toBe(webRes.rawKeyB64);

    const cachedRes = await decryptVaultWithRawKey(envelope, webRes.rawKeyB64, {
      forcePureJs: true,
    });
    expect(cachedRes).toEqual(SAMPLE_PAYLOAD);
  });

  it('rejects wrong passcodes and tampered envelopes with VaultAuthError', async () => {
    const envelope = await encryptVaultForTest(SAMPLE_PAYLOAD, 'dummy-test-pass-9999', 500);

    await expect(decryptVaultWithPasscode(envelope, 'wrong-pass')).rejects.toThrow(VaultAuthError);
    await expect(
      decryptVaultWithPasscode(envelope, 'wrong-pass', { forcePureJs: true }),
    ).rejects.toThrow(VaultAuthError);

    const tampered: VaultEnvelope = {
      ...envelope,
      ct: `${envelope.ct.slice(0, -4)}AAAA`,
    };
    await expect(decryptVaultWithPasscode(tampered, 'dummy-test-pass-9999')).rejects.toThrow(
      VaultAuthError,
    );
  });

  it('ships a valid vault envelope in src/data/vault.enc.json and rejects invalid passcodes', async () => {
    const envelope = vaultEncRaw as VaultEnvelope;
    expect(envelope.v).toBe(1);
    expect(envelope.alg).toBe('PBKDF2-SHA256/AES-256-CTR+HMAC-SHA256');
    expect(envelope.enc).toBe('gzip');
    expect(envelope.iter).toBeGreaterThanOrEqual(100_000);
    if (VAULT_ENABLED) {
      expect(envelope.salt.length).toBeGreaterThan(10);
      expect(envelope.iv.length).toBeGreaterThan(10);
      expect(envelope.mac.length).toBeGreaterThan(10);
      expect(envelope.ct.length).toBeGreaterThan(1000);
    } else {
      expect(envelope.salt).toBe('');
      expect(envelope.iv).toBe('');
      expect(envelope.mac).toBe('');
      expect(envelope.ct).toBe('');
    }

    await expect(decryptVaultWithPasscode(envelope, '00000000')).rejects.toThrow(VaultAuthError);
  });
});
