import { KeyRound } from 'lucide-react';
import React from 'react';
import { VaultAuthError } from '../utils/vaultCrypto';
import { Dialog, VerificationCodeInput, type VerificationVerifyResult } from './bui';

interface VaultUnlockModalProps {
  open: boolean;
  onClose: () => void;
  onSubmitPasscode: (passcode: string) => Promise<void>;
}

const VaultUnlockForm: React.FC<{
  onSubmitPasscode: (passcode: string) => Promise<void>;
}> = ({ onSubmitPasscode }) => {
  const handleVerify = async (code: string): Promise<VerificationVerifyResult> => {
    try {
      await onSubmitPasscode(code);
      return { ok: true };
    } catch (err) {
      if (err instanceof VaultAuthError) {
        return { ok: false, error: err.message };
      }
      return { ok: false, error: '解密失败，请检查解锁码或浏览器环境' };
    }
  };

  return (
    <div className="p-3.5 sm:p-5">
      <VerificationCodeInput
        length={8}
        masked
        autoFocus
        label="8 位私密解锁码"
        headerLeft="输入 8 位解锁码"
        idleText="输满 8 位后自动在本地浏览器解密校验"
        checkingText="本地解密校验中…"
        successLabel="已解锁"
        successText="校验通过，正在进入冲刺资料…"
        defaultErrorText="解锁码不正确，请重试"
        onVerify={handleVerify}
      />
    </div>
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
      {open && <VaultUnlockForm onSubmitPasscode={onSubmitPasscode} />}
    </Dialog>
  );
};
