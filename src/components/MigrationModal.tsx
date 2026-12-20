import {
  ArrowRightLeft,
  Check,
  Clock,
  Copy,
  Download,
  ExternalLink,
  RefreshCw,
} from 'lucide-react';
import React, { useEffect, useState } from 'react';
import { cn } from '../lib/utils';
import type { MockExamRecord, QuestionRecord, SectionNote } from '../types';
import {
  CloudSyncError,
  type CloudSyncUploadResult,
  formatSyncCountdown,
  uploadCloudSync,
} from '../utils/cloudSync';
import { NEW_SIZHENG_URL, buildBackupPayload, getLocalDateKey } from '../utils/storage';
import { Badge, Button, Dialog, InlineAlert, type InlineAlertTone, buttonVariants } from './bui';

interface MigrationModalProps {
  open: boolean;
  records: Record<string, QuestionRecord>;
  examHistory: MockExamRecord[];
  customNotesMap: Record<string, SectionNote>;
  examDate: string;
  onClose: () => void;
  onNotify: (msg: string) => void;
}

interface TransferAlert {
  tone: InlineAlertTone;
  title: string;
  description?: string;
}

function fallbackCopyText(text: string): boolean {
  try {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.setAttribute('readonly', 'true');
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    textarea.style.pointerEvents = 'none';
    document.body.appendChild(textarea);
    textarea.select();
    textarea.setSelectionRange(0, text.length);
    const ok = document.execCommand('copy');
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

const MigrationModalContent: React.FC<Omit<MigrationModalProps, 'open'>> = ({
  records,
  examHistory,
  customNotesMap,
  examDate,
  onClose,
  onNotify,
}) => {
  const [busy, setBusy] = useState(false);
  const [alert, setAlert] = useState<TransferAlert | null>(null);
  const [uploadResult, setUploadResult] = useState<CloudSyncUploadResult | null>(null);
  const [copied, setCopied] = useState(false);
  const [cooldownUntil, setCooldownUntil] = useState<number | null>(null);
  const [nowTs, setNowTs] = useState(() => Date.now());

  const recordCount = Object.keys(records).length;
  const wrongCount = Object.values(records).filter((r) => r.inWrongBook).length;

  useEffect(() => {
    const activeTimer =
      (uploadResult && uploadResult.expiresAt > nowTs) ||
      (cooldownUntil !== null && cooldownUntil > nowTs);
    if (!activeTimer) return;
    const id = window.setInterval(() => {
      setNowTs(Date.now());
    }, 500);
    return () => window.clearInterval(id);
  }, [uploadResult, cooldownUntil, nowTs]);

  const cooldownSec =
    cooldownUntil && cooldownUntil > nowTs ? Math.ceil((cooldownUntil - nowTs) / 1000) : 0;
  const remainingSec = uploadResult
    ? Math.max(0, Math.ceil((uploadResult.expiresAt - nowTs) / 1000))
    : 0;
  const uploadExpired = Boolean(uploadResult && remainingSec <= 0);
  const progressPct = uploadResult
    ? Math.max(0, Math.min(100, (remainingSec / Math.max(1, uploadResult.ttlSec)) * 100))
    : 0;

  const handleGenerateCode = async () => {
    if (busy || cooldownSec > 0) return;
    setBusy(true);
    setAlert(null);
    setCopied(false);
    try {
      const payload = buildBackupPayload({
        examDate,
        records,
        examHistory,
        customNotes: customNotesMap,
      });
      const result = await uploadCloudSync(payload);
      setNowTs(Date.now());
      setUploadResult(result);
      onNotify(
        `已生成 6 位转移码 ${result.code}，${Math.max(1, Math.round(result.ttlSec / 60))} 分钟内有效`,
      );
    } catch (err) {
      if (err instanceof CloudSyncError) {
        if (err.retryAfterSec && err.retryAfterSec > 0) {
          setNowTs(Date.now());
          setCooldownUntil(Date.now() + err.retryAfterSec * 1000);
        }
        setAlert({
          tone: err.retryAfterSec ? 'warning' : 'danger',
          title: err.message,
          description: err.retryAfterSec
            ? `请等待 ${err.retryAfterSec} 秒后再试，也可直接使用下方 JSON 导出备份。`
            : '也可以先使用下方「导出 JSON 备份」，在新站手动导入。',
        });
      } else {
        setAlert({
          tone: 'danger',
          title: '生成转移码失败，请稍后重试',
          description: '也可以先使用下方「导出 JSON 备份」，在新站手动导入。',
        });
      }
    } finally {
      setBusy(false);
    }
  };

  const handleCopyCode = async () => {
    if (!uploadResult || uploadExpired) return;
    let ok = false;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(uploadResult.code);
        ok = true;
      }
    } catch {
      ok = false;
    }
    if (!ok) {
      ok = fallbackCopyText(uploadResult.code);
    }
    setCopied(true);
    onNotify(ok ? '转移码已复制到剪贴板' : `请手动复制转移码：${uploadResult.code}`);
    window.setTimeout(() => setCopied(false), 1800);
  };

  const handleExportJson = () => {
    const payload = buildBackupPayload({
      examDate,
      records,
      examHistory,
      customNotes: customNotesMap,
    });
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `xigai-backup-${getLocalDateKey()}.json`;
    a.click();
    URL.revokeObjectURL(url);
    onNotify('已导出习概学习进度 JSON 备份');
  };

  return (
    <div className="space-y-3.5 p-3.5 sm:space-y-4 sm:p-5">
      <div className="rounded-xl border border-amber-200/90 bg-amber-50/75 px-3.5 py-2.5 text-xs leading-relaxed text-amber-950 dark:border-amber-500/25 dark:bg-amber-950/30 dark:text-amber-100">
        <p className="font-medium">
          习概与马原已合并至新站 <span className="bui-mono font-semibold">sz.buugoo.com</span>
          ，后续新题库、勘误热补丁、账号多端云同步与题目讨论仅在新站持续更新。
        </p>
        <p className="mt-1 text-amber-800/90 dark:text-amber-200/90">
          你仍可继续留在此习概独立站正常刷题，但本独立站后续将不再更新。
        </p>
      </div>

      {alert && (
        <InlineAlert
          tone={alert.tone}
          title={alert.title}
          description={
            cooldownSec > 0 && alert.tone === 'warning'
              ? `防滥用冷却中：还需等待 ${cooldownSec} 秒。`
              : alert.description
          }
          onDismiss={() => setAlert(null)}
        />
      )}

      {/* One-Click Transfer Code Section */}
      <div className="space-y-2.5 rounded-2xl border border-zinc-200 bg-zinc-50/70 p-3.5 dark:border-zinc-800 dark:bg-zinc-900/50">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-semibold text-zinc-950 dark:text-zinc-50">
            一键生成进度转移码
          </span>
          <span className="text-[11px] text-zinc-500 tabular-nums dark:text-zinc-400">
            本机：{recordCount} 题 · {wrongCount} 错题 · {examHistory.length} 模考
          </span>
        </div>

        {uploadResult && (
          <div className="rounded-[20px] bg-[#efefef] p-1 text-neutral-900 dark:bg-[#1c1c1c] dark:text-neutral-50">
            <div className="flex h-8 items-center justify-between gap-2 pr-2 pl-3 text-[11px]">
              <span className="truncate font-medium text-neutral-700 dark:text-neutral-300">
                {uploadExpired ? '转移码已失效并从服务器销毁' : '6 位转移码（接收后即刻销毁）'}
              </span>
              <span
                className={cn(
                  'bui-mono inline-flex shrink-0 items-center gap-1 font-semibold tabular-nums',
                  uploadExpired
                    ? 'text-red-600 dark:text-red-400'
                    : remainingSec <= 60
                      ? 'text-amber-600 dark:text-amber-400'
                      : 'text-emerald-600 dark:text-emerald-400',
                )}
              >
                <Clock aria-hidden="true" className="size-3" />
                {uploadExpired ? '已销毁 0s' : `剩余 ${formatSyncCountdown(remainingSec)}`}
              </span>
            </div>

            <div className="flex h-[70px] flex-col items-center justify-center rounded-[16px] bg-white px-3 ring-1 ring-black/[0.08] shadow-[0_1px_2px_rgb(0_0_0/0.04),0_6px_20px_-10px_rgb(0_0_0/0.12)] min-[360px]:h-[76px] sm:px-4 dark:bg-neutral-900 dark:ring-white/10">
              <div
                className="flex items-center justify-center"
                aria-label={`转移码 ${uploadResult.code}`}
              >
                {uploadResult.code.split('').map((digit, idx) => (
                  <React.Fragment key={idx}>
                    {idx === 3 && (
                      <span
                        aria-hidden="true"
                        className="ml-1 flex w-3 items-center justify-center min-[360px]:ml-[5px] min-[360px]:w-3.5"
                      >
                        <span className="h-px w-2.5 bg-neutral-300 dark:bg-neutral-600" />
                      </span>
                    )}
                    <span
                      className={cn(
                        'flex h-[40px] w-[30px] items-center justify-center rounded-[10px] text-[19px] font-medium tabular-nums min-[360px]:h-[44px] min-[360px]:w-[34px] min-[420px]:h-[48px] min-[420px]:w-[40px] min-[420px]:text-[21px]',
                        idx > 0 && 'ml-1 min-[360px]:ml-[5px]',
                        uploadExpired
                          ? 'bg-neutral-900/[0.04] text-neutral-400 line-through dark:bg-white/[0.04] dark:text-neutral-600'
                          : 'bg-neutral-900/[0.055] text-neutral-950 ring-1 ring-neutral-900/[0.08] dark:bg-white/[0.08] dark:text-neutral-50 dark:ring-white/10',
                      )}
                    >
                      {digit}
                    </span>
                  </React.Fragment>
                ))}
              </div>
            </div>

            <div className="flex h-8 items-center justify-between gap-2 pr-1.5 pl-3 text-[11px] text-neutral-500 dark:text-neutral-400">
              <div className="flex min-w-0 flex-1 items-center gap-2">
                <span className="truncate">
                  {(uploadResult.compressedBytes / 1024).toFixed(1)} KiB · 10 分钟有效
                </span>
                <div className="h-1 max-w-[90px] flex-1 overflow-hidden rounded-full bg-black/10 dark:bg-white/10">
                  <div
                    className={cn(
                      'h-full rounded-full transition-all duration-200',
                      uploadExpired
                        ? 'bg-red-500'
                        : remainingSec <= 60
                          ? 'bg-amber-500'
                          : 'bg-emerald-500',
                    )}
                    style={{ width: `${progressPct}%` }}
                  />
                </div>
              </div>

              {!uploadExpired && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void handleCopyCode()}
                  className="h-7 shrink-0 px-2 text-xs text-neutral-800 dark:text-neutral-200"
                >
                  {copied ? (
                    <>
                      <Check aria-hidden="true" className="size-3.5 text-emerald-600" />
                      <span>已复制</span>
                    </>
                  ) : (
                    <>
                      <Copy aria-hidden="true" className="size-3.5" />
                      <span>复制转移码</span>
                    </>
                  )}
                </Button>
              )}
            </div>
          </div>
        )}

        {(!uploadResult || uploadExpired) && (
          <Button
            size="sm"
            variant={uploadResult ? 'outline' : 'default'}
            disabled={busy || cooldownSec > 0}
            onClick={() => void handleGenerateCode()}
            className="w-full gap-1.5"
          >
            <RefreshCw aria-hidden="true" className={cn('size-3.5', busy && 'animate-spin')} />
            <span>
              {busy
                ? '正在生成转移码…'
                : cooldownSec > 0
                  ? `冷却中（${cooldownSec}s）`
                  : uploadExpired
                    ? '重新生成 6 位转移码（10 分钟有效）'
                    : '一键生成 6 位转移码（10 分钟有效）'}
            </span>
          </Button>
        )}

        <p className="text-[11px] leading-relaxed text-zinc-500 dark:text-zinc-400">
          前往新站后点击「备份与设置」→「导入旧站数据」，选择「习概」输入此 6
          位转移码即可无损迁入（10 分钟内有效，接收后自动销毁）。
        </p>

        <div className="flex items-center justify-end border-t border-zinc-200/70 pt-2 dark:border-zinc-800/80">
          <Button
            variant="ghost"
            size="xs"
            onClick={handleExportJson}
            className="gap-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            <Download aria-hidden="true" className="size-3" />
            <span>导出 JSON 备份 (.json)</span>
          </Button>
        </div>
      </div>

      {/* Action Buttons */}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <a
          href={NEW_SIZHENG_URL}
          target="_blank"
          rel="noopener noreferrer"
          className={cn(buttonVariants({ size: 'sm' }), 'w-full gap-1.5')}
        >
          <span>前往布谷思政通 (sz.buugoo.com)</span>
          <ExternalLink aria-hidden="true" className="size-3.5" />
        </a>
        <Button variant="outline" size="sm" onClick={onClose} className="w-full">
          继续使用当前独立站
        </Button>
      </div>
    </div>
  );
};

export const MigrationModal: React.FC<MigrationModalProps> = ({ open, onClose, ...rest }) => {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="md"
      title={
        <span className="inline-flex items-center gap-2">
          <ArrowRightLeft aria-hidden="true" className="size-4 text-zinc-700 dark:text-zinc-300" />
          <span>已合并升级至布谷思政通</span>
        </span>
      }
      headerExtra={
        <Badge variant="warning" size="sm">
          独立站已停更
        </Badge>
      }
      description="马原与习概已整合至统一新站，支持多端云同步与持续更新"
    >
      {open && <MigrationModalContent onClose={onClose} {...rest} />}
    </Dialog>
  );
};
