import { KeyRound, Loader2 } from 'lucide-react';
import React, { useState } from 'react';
import { FOCUS_RING } from '../lib/motion';
import { cn } from '../lib/utils';
import { VaultAuthError } from '../utils/vaultCrypto';
import { Button, Dialog, InlineAlert } from './bui';

interface VaultUnlockModalProps {
  open: boolean;
  onClose: () => void;
  onSubmitPasscode: (passcode: string) => Promise<void>;
}

const VaultUnlockForm: React.FC<{
  onClose: () => void;
  onSubmitPasscode: (passcode: string) => Promise<void>;
}> = ({ onClose, onSubmitPasscode }) => {
  const [passcode, setPasscode] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    if (!passcode.trim()) {
      setErrorMsg('请输入解锁码');
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      await onSubmitPasscode(passcode);
    } catch (err) {
      if (err instanceof VaultAuthError) {
        setErrorMsg(err.message);
      } else {
        setErrorMsg('解密失败，请检查解锁码或浏览器环境');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-4 p-5">
      <div>
        <label
          htmlFor="vault-passcode-input"
          className="mb-1.5 block text-xs font-medium text-zinc-700 dark:text-zinc-300"
        >
          解锁码
        </label>
        <input
          id="vault-passcode-input"
          type="password"
          inputMode="numeric"
          autoComplete="off"
          autoFocus
          value={passcode}
          onChange={(e) => {
            setPasscode(e.target.value);
            if (errorMsg) setErrorMsg(null);
          }}
          placeholder="请输入解锁码"
          disabled={submitting}
          className={cn(
            'h-10 w-full rounded-xl border border-zinc-200 bg-white px-3.5 text-base tracking-widest text-zinc-950 placeholder:tracking-normal placeholder:text-zinc-400 sm:text-sm dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-50 dark:placeholder:text-zinc-500',
            FOCUS_RING,
          )}
        />
      </div>

      {errorMsg && <InlineAlert tone="danger" title={errorMsg} />}

      <div className="flex items-center justify-end gap-2 pt-1">
        <Button variant="ghost" size="sm" onClick={onClose} disabled={submitting}>
          取消
        </Button>
        <Button type="submit" variant="default" size="sm" disabled={submitting} className="gap-1.5">
          {submitting && <Loader2 aria-hidden="true" className="size-3.5 animate-spin" />}
          <span>{submitting ? '解密中…' : '解锁'}</span>
        </Button>
      </div>
    </form>
  );
};

export const VaultUnlockModal: React.FC<VaultUnlockModalProps> = ({
  open,
  onClose,
  onSubmitPasscode,
}) => {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      closeOnBackdropClick={false}
      size="sm"
      title={
        <span className="inline-flex items-center gap-2">
          <KeyRound aria-hidden="true" className="size-4 text-zinc-700 dark:text-zinc-300" />
          <span>私密资料解锁</span>
        </span>
      }
      description="输入专属解锁码以在本地解密加载私密冲刺资料"
    >
      {open && <VaultUnlockForm onClose={onClose} onSubmitPasscode={onSubmitPasscode} />}
    </Dialog>
  );
};
