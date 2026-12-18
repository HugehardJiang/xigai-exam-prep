import {
  Check,
  CheckCircle2,
  Copy,
  Database,
  Lock,
  Server,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import React, { useId, useState } from 'react';
import { FOCUS_RING } from '../lib/motion';
import { cn } from '../lib/utils';
import {
  type TelemetrySetupApplyResponse,
  type TelemetrySetupPayload,
  type TelemetrySetupTestResponse,
  applyTelemetrySetup,
  testTelemetrySetup,
} from '../utils/telemetry';
import { Badge, Button, Card, CardContent, Dialog, InlineAlert, SwitchPill } from './bui';

interface TelemetrySetupModalProps {
  open: boolean;
  onClose: () => void;
  onCompleted: () => void;
}

const INPUT_CLS = cn(
  'h-9 w-full rounded-lg border border-zinc-200 bg-white px-3 text-xs text-zinc-900 placeholder:text-zinc-400 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-500',
  FOCUS_RING,
);

export const TelemetrySetupModal: React.FC<TelemetrySetupModalProps> = ({
  open,
  onClose,
  onCompleted,
}) => {
  const mysqlSwitchId = useId();
  const [form, setForm] = useState<TelemetrySetupPayload>(() => ({
    redisHost: '127.0.0.1',
    redisPort: 6379,
    redisPassword: '',
    redisDb: 0,
    mysqlEnabled: true,
    mysqlHost: '127.0.0.1',
    mysqlPort: 3306,
    mysqlUser: 'xigai',
    mysqlPassword: '',
    mysqlDatabase: 'xigai_telemetry',
    allowedOrigins:
      typeof window !== 'undefined' && window.location.origin.startsWith('http')
        ? window.location.origin
        : 'https://xg.buugoo.com',
    minSamples: 5,
    workers: 4,
  }));

  const [testing, setTesting] = useState(false);
  const [applying, setApplying] = useState(false);
  const [testResult, setTestResult] = useState<TelemetrySetupTestResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [applyResult, setApplyResult] = useState<TelemetrySetupApplyResponse | null>(null);
  const [copiedToken, setCopiedToken] = useState(false);

  const handleTest = async () => {
    setTesting(true);
    setErrorMsg(null);
    try {
      const res = await testTelemetrySetup(form);
      setTestResult(res);
    } catch {
      setErrorMsg('无法连接配置检测接口，请确认服务已启动或配置入口未被锁定。');
    } finally {
      setTesting(false);
    }
  };

  const handleApply = async (e: React.FormEvent) => {
    e.preventDefault();
    setApplying(true);
    setErrorMsg(null);
    try {
      const res = await applyTelemetrySetup(form);
      if (res.ok && res.locked) {
        setApplyResult(res);
        onCompleted();
      } else {
        setErrorMsg(res.message || res.redis?.message || res.mysql?.message || '保存配置失败');
        if (res.redis && res.mysql) {
          setTestResult({ ok: false, redis: res.redis, mysql: res.mysql });
        }
      }
    } catch {
      setErrorMsg('请求失败，可能当前入口已被锁定或返回了 404。');
    } finally {
      setApplying(false);
    }
  };

  const handleCopyToken = async () => {
    if (!applyResult?.adminToken) return;
    try {
      await navigator.clipboard.writeText(applyResult.adminToken);
      setCopiedToken(true);
      window.setTimeout(() => setCopiedToken(false), 2000);
    } catch {
      // Ignore clipboard failure
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="lg"
      title={applyResult ? '遥测配置已生效并永久锁定' : '首次部署 · 配置全站答题遥测服务'}
      description={
        applyResult
          ? 'Web 配置入口现已彻底关闭（404），今后仅支持在服务器 SSH 命令行重置。'
          : '检测到当前服务器尚未初始化 telemetry.env。配置完成后该弹窗和接口将永久锁定，避免被外部访问。'
      }
      headerExtra={
        <Badge variant={applyResult ? 'success' : 'warning'} size="sm">
          <Lock aria-hidden="true" className="size-3" />
          <span>{applyResult ? '已锁定' : '一次性向导'}</span>
        </Badge>
      }
    >
      {applyResult ? (
        <div className="space-y-4">
          <InlineAlert tone="success" title="Redis / MySQL 已连通并写入 telemetry.env (0600)">
            <div className="mt-1 space-y-1 text-xs leading-relaxed">
              {applyResult.redis?.message && <p>Redis：{applyResult.redis.message}</p>}
              {applyResult.mysql?.message && <p>MySQL：{applyResult.mysql.message}</p>}
              {applyResult.needsRestartForWorkers && (
                <p className="font-medium text-emerald-800 dark:text-emerald-200">
                  单进程热激活已立即生效；如需启用配置的 {applyResult.workers} 个多进程
                  Worker，请在服务器执行一次 <code className="bui-mono">xigai restart</code>。
                </p>
              )}
            </div>
          </InlineAlert>

          {applyResult.adminToken && (
            <Card radius="xl" surface="subtle">
              <CardContent className="space-y-2 p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                    Admin Token（访问 /api/telemetry/summary 凭证，仅展示一次）
                  </span>
                  <Button variant="outline" size="xs" onClick={handleCopyToken} className="gap-1">
                    {copiedToken ? (
                      <Check aria-hidden="true" className="size-3 text-emerald-600" />
                    ) : (
                      <Copy aria-hidden="true" className="size-3" />
                    )}
                    <span>{copiedToken ? '已复制' : '复制'}</span>
                  </Button>
                </div>
                <code className="bui-mono block break-all rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs text-zinc-800 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-200">
                  {applyResult.adminToken}
                </code>
              </CardContent>
            </Card>
          )}

          <div className="rounded-xl border border-zinc-200 bg-zinc-50/70 p-3.5 text-xs leading-relaxed text-zinc-600 dark:border-zinc-800 dark:bg-zinc-900/40 dark:text-zinc-400">
            <p className="font-semibold text-zinc-900 dark:text-zinc-100">常用 SSH 运维命令：</p>
            <p className="mt-1">
              • 检查数据库实时连接状态：
              <code className="bui-mono ml-1 rounded bg-zinc-200/70 px-1.5 py-0.5 text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100">
                xigai telemetry-status
              </code>
            </p>
            <p className="mt-1">
              • 如需重新开放此配置向导：
              <code className="bui-mono ml-1 rounded bg-zinc-200/70 px-1.5 py-0.5 text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100">
                xigai telemetry-reset
              </code>
            </p>
          </div>

          <div className="flex justify-end">
            <Button size="sm" onClick={onClose}>
              完成并开始刷题
            </Button>
          </div>
        </div>
      ) : (
        <form onSubmit={handleApply} className="space-y-4">
          <InlineAlert tone="info" title="架构建议：8G 源站托管数据库 + 1G 节点纯反代">
            <p className="mt-0.5 text-xs leading-relaxed">
              若本网站通过国内 1G 宝塔反代访问 8G 源站，建议直接在 8G 源站填写本机 Redis +
              MySQL（均填 <code className="bui-mono">127.0.0.1</code>）。
            </p>
          </InlineAlert>

          {/* Redis Section */}
          <Card radius="xl" surface="subtle">
            <CardContent className="space-y-3 p-4">
              <div className="flex items-center gap-2 text-xs font-semibold text-zinc-950 dark:text-zinc-50">
                <Server aria-hidden="true" className="size-3.5 text-rose-500" />
                <span>Redis（热点去重与并发队列 · 必填）</span>
              </div>
              <div className="grid gap-3 sm:grid-cols-4">
                <label className="space-y-1 text-[11px] text-zinc-600 sm:col-span-2 dark:text-zinc-400">
                  <span>主机地址</span>
                  <input
                    required
                    value={form.redisHost}
                    onChange={(e) => setForm((f) => ({ ...f, redisHost: e.target.value }))}
                    placeholder="127.0.0.1"
                    className={INPUT_CLS}
                  />
                </label>
                <label className="space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                  <span>端口</span>
                  <input
                    required
                    type="number"
                    min={1}
                    max={65535}
                    value={form.redisPort}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, redisPort: Number(e.target.value) || 6379 }))
                    }
                    className={INPUT_CLS}
                  />
                </label>
                <label className="space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                  <span>DB 编号</span>
                  <input
                    type="number"
                    min={0}
                    max={15}
                    value={form.redisDb}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, redisDb: Number(e.target.value) || 0 }))
                    }
                    className={INPUT_CLS}
                  />
                </label>
              </div>
              <label className="block space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                <span>Redis 密码（无密码请留空）</span>
                <input
                  type="password"
                  autoComplete="new-password"
                  value={form.redisPassword}
                  onChange={(e) => setForm((f) => ({ ...f, redisPassword: e.target.value }))}
                  placeholder="可选"
                  className={INPUT_CLS}
                />
              </label>
            </CardContent>
          </Card>

          {/* MySQL Section */}
          <Card radius="xl" surface="subtle">
            <CardContent className="space-y-3 p-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-semibold text-zinc-950 dark:text-zinc-50">
                  <Database aria-hidden="true" className="size-3.5 text-sky-600" />
                  <span>MySQL（异步持久化 · 保存时自动建库建表）</span>
                </div>
                <div className="flex items-center gap-2">
                  <label
                    htmlFor={mysqlSwitchId}
                    className="cursor-pointer text-[11px] text-zinc-500 dark:text-zinc-400"
                  >
                    {form.mysqlEnabled ? '已启用' : '纯 Redis 模式'}
                  </label>
                  <SwitchPill
                    id={mysqlSwitchId}
                    size="sm"
                    checked={form.mysqlEnabled}
                    onCheckedChange={(checked) => setForm((f) => ({ ...f, mysqlEnabled: checked }))}
                  />
                </div>
              </div>

              {form.mysqlEnabled && (
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                    <span>MySQL 主机地址</span>
                    <input
                      required
                      value={form.mysqlHost}
                      onChange={(e) => setForm((f) => ({ ...f, mysqlHost: e.target.value }))}
                      placeholder="127.0.0.1"
                      className={INPUT_CLS}
                    />
                  </label>
                  <label className="space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                    <span>端口</span>
                    <input
                      required
                      type="number"
                      min={1}
                      max={65535}
                      value={form.mysqlPort}
                      onChange={(e) =>
                        setForm((f) => ({ ...f, mysqlPort: Number(e.target.value) || 3306 }))
                      }
                      className={INPUT_CLS}
                    />
                  </label>
                  <label className="space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                    <span>用户名</span>
                    <input
                      required
                      value={form.mysqlUser}
                      onChange={(e) => setForm((f) => ({ ...f, mysqlUser: e.target.value }))}
                      placeholder="xigai"
                      className={INPUT_CLS}
                    />
                  </label>
                  <label className="space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                    <span>数据库名</span>
                    <input
                      required
                      value={form.mysqlDatabase}
                      onChange={(e) => setForm((f) => ({ ...f, mysqlDatabase: e.target.value }))}
                      placeholder="xigai_telemetry"
                      className={INPUT_CLS}
                    />
                  </label>
                  <label className="space-y-1 text-[11px] text-zinc-600 sm:col-span-2 dark:text-zinc-400">
                    <span>MySQL 密码</span>
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={form.mysqlPassword}
                      onChange={(e) => setForm((f) => ({ ...f, mysqlPassword: e.target.value }))}
                      placeholder="请输入数据库密码"
                      className={INPUT_CLS}
                    />
                  </label>
                </div>
              )}
            </CardContent>
          </Card>

          {/* Runtime Options */}
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="space-y-1 text-[11px] text-zinc-600 sm:col-span-2 dark:text-zinc-400">
              <span>允许站点 Origin</span>
              <input
                value={form.allowedOrigins}
                onChange={(e) => setForm((f) => ({ ...f, allowedOrigins: e.target.value }))}
                placeholder="https://xg.buugoo.com"
                className={INPUT_CLS}
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                <span>最小样本</span>
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={form.minSamples}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, minSamples: Number(e.target.value) || 5 }))
                  }
                  className={INPUT_CLS}
                />
              </label>
              <label className="space-y-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                <span>Worker数</span>
                <input
                  type="number"
                  min={1}
                  max={16}
                  value={form.workers}
                  onChange={(e) => setForm((f) => ({ ...f, workers: Number(e.target.value) || 4 }))}
                  className={INPUT_CLS}
                />
              </label>
            </div>
          </div>

          {testResult && (
            <div className="space-y-1.5 rounded-xl border border-zinc-200 bg-zinc-50 px-3.5 py-2.5 text-xs dark:border-zinc-800 dark:bg-zinc-900/50">
              <div className="flex items-center gap-1.5">
                {testResult.redis.ok ? (
                  <CheckCircle2 aria-hidden="true" className="size-3.5 shrink-0 text-emerald-600" />
                ) : (
                  <XCircle aria-hidden="true" className="size-3.5 shrink-0 text-rose-600" />
                )}
                <span>{testResult.redis.message}</span>
              </div>
              <div className="flex items-center gap-1.5">
                {testResult.mysql.ok ? (
                  <CheckCircle2 aria-hidden="true" className="size-3.5 shrink-0 text-emerald-600" />
                ) : (
                  <XCircle aria-hidden="true" className="size-3.5 shrink-0 text-rose-600" />
                )}
                <span>{testResult.mysql.message}</span>
              </div>
            </div>
          )}

          {errorMsg && (
            <InlineAlert tone="danger" title="配置未通过校验">
              <p className="mt-0.5 text-xs">{errorMsg}</p>
            </InlineAlert>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <span className="inline-flex items-center gap-1 text-[11px] text-zinc-400 dark:text-zinc-500">
              <ShieldAlert aria-hidden="true" className="size-3.5" />
              保存后仅可通过 SSH 命令行重置
            </span>
            <div className="flex items-center gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={onClose}>
                暂不配置
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={testing}
                onClick={handleTest}
              >
                {testing ? '正在检测…' : '测试连通性'}
              </Button>
              <Button type="submit" size="sm" disabled={applying}>
                {applying ? '正在初始化…' : '保存并永久锁定配置入口'}
              </Button>
            </div>
          </div>
        </form>
      )}
    </Dialog>
  );
};
