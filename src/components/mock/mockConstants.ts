import type { BankMeta } from '../../types';
import {
  MOCK_MULTIPLE_TARGET,
  MOCK_SINGLE_TARGET,
  type MockExamSource,
} from '../../utils/examGenerator';

export interface MockSourceOption {
  id: MockExamSource;
  label: string;
  badge?: string;
}

export function getMockSourceOptions(banks: readonly BankMeta[]): MockSourceOption[] {
  const options: MockSourceOption[] = [{ id: 'all_dedup', label: '全库合并去重 (推荐)' }];
  for (const bank of banks) {
    if (bank.singleCount >= MOCK_SINGLE_TARGET && bank.multipleCount >= MOCK_MULTIPLE_TARGET) {
      options.push({
        id: bank.id,
        label: bank.name,
        badge: bank.id === 'jingxuan' ? '新' : undefined,
      });
    }
  }
  return options;
}

export function formatCountdown(sec: number): string {
  const s = Math.max(0, sec);
  const mm = Math.floor(s / 60)
    .toString()
    .padStart(2, '0');
  const ss = (s % 60).toString().padStart(2, '0');
  return `${mm}:${ss}`;
}
