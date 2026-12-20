import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  CloudSyncError,
  DEFAULT_SYNC_TTL_SEC,
  downloadCloudSync,
  formatSyncCountdown,
  uploadCloudSync,
} from '../cloudSync';
import { buildBackupPayload } from '../storage';

const sampleBackup = buildBackupPayload({
  examDate: '2027-01-05',
  records: {
    'sizheng-ch0-s1-s-001': {
      questionId: 'sizheng-ch0-s1-s-001',
      attempts: 1,
      correctCount: 1,
      wrongCount: 0,
      consecutiveCorrect: 1,
      inWrongBook: false,
      bookmarked: false,
      ebbinghausStage: 2,
      nextReviewAt: null,
      lastAttemptAt: 1700000000000,
      lastWrongAt: null,
      lastResult: 'correct',
    },
  },
  examHistory: [],
  customNotes: {},
});

describe('cloudSync client', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('uploads backup payload and returns 6-digit metadata', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          ok: true,
          code: '492817',
          ttlSec: 600,
          expiresAt: 1700000600000,
          compressedBytes: 312,
          recordCount: 1,
          examCount: 0,
          noteCount: 0,
        }),
        { status: 201, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    const res = await uploadCloudSync(sampleBackup);
    expect(res.code).toBe('492817');
    expect(res.ttlSec).toBe(600);
    expect(res.recordCount).toBe(1);
    expect(fetchMock).toHaveBeenCalledWith(
      './api/sync/upload',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('falls back to 600s TTL and formats countdown cleanly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ ok: true, code: '492817' }), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    const res = await uploadCloudSync(sampleBackup);
    expect(res.ttlSec).toBe(DEFAULT_SYNC_TTL_SEC);
    expect(formatSyncCountdown(600)).toBe('10:00');
    expect(formatSyncCountdown(598)).toBe('09:58');
    expect(formatSyncCountdown(45)).toBe('45s');
    expect(formatSyncCountdown(0)).toBe('0s');
  });

  it('downloads and validates backup payload for valid 6-digit code', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true, payload: sampleBackup }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const parsed = await downloadCloudSync('492817');
    expect(parsed.app).toBe('xigai-exam-prep');
    expect(parsed.records['sizheng-ch0-s1-s-001']?.correctCount).toBe(1);
  });

  it('rejects non-6-digit codes locally before hitting network', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(downloadCloudSync('1234')).rejects.toMatchObject({
      code: 'invalid_code',
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('parses rate-limit retryAfterSec from 429 response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            ok: false,
            error: 'rate_limited',
            message: '操作过于频繁，请 30 秒后再试',
            retryAfterSec: 30,
          }),
          {
            status: 429,
            headers: { 'Content-Type': 'application/json', 'Retry-After': '30' },
          },
        ),
      ),
    );

    try {
      await downloadCloudSync('492817');
      throw new Error('Expected CloudSyncError');
    } catch (err) {
      expect(err).toBeInstanceOf(CloudSyncError);
      expect((err as CloudSyncError).code).toBe('rate_limited');
      expect((err as CloudSyncError).retryAfterSec).toBe(30);
    }
  });
});
