import type { VaultBankId } from './vault';

export type BankId = string;
export type AnyBankId = BankId | VaultBankId;
export type BankFilter = 'all' | BankId;
export type QuestionType = 'judge' | 'single' | 'multiple';
export type WrongBookMode = 'spaced' | 'manual';

export interface OptionItem {
  key: string;
  text: string;
}

export interface Question {
  id: string;
  bankId: AnyBankId;
  bankName: string;
  chapterId: string;
  chapterTitle: string;
  sectionId: string;
  sectionTitle: string;
  type: QuestionType;
  number: number;
  stem: string;
  options: OptionItem[];
  answer: string[];
  answerStr: string;
  subTopic?: string;
  explanation?: string;
  answerNote?: string;
  notePointIds?: string[];
  mergedBankNames?: string[];
}

export interface BankMeta {
  id: BankId;
  name: string;
  sourceFile: string;
  description: string;
  judgeCount: number;
  singleCount: number;
  multipleCount: number;
  totalCount: number;
}

export interface SectionMeta {
  id: string;
  chapterId: string;
  index: number;
  title: string;
  judgeCount: number;
  singleCount: number;
  multipleCount: number;
  totalCount: number;
}

export interface ChapterMeta {
  id: string;
  index: number;
  title: string;
  subtitle: string;
  sections: SectionMeta[];
}

export interface QuestionBankMeta {
  title: string;
  totalBanks: number;
  totalChapters: number;
  totalSections: number;
  totalQuestions: number;
  judgeCount: number;
  singleCount: number;
  multipleCount: number;
  generatedAt: string;
}

export interface QuestionBank {
  meta: QuestionBankMeta;
  banks: BankMeta[];
  chapters: ChapterMeta[];
  questions: Question[];
}

export interface NotePoint {
  id: string;
  heading: string;
  content: string;
  tags?: string[];
}

export interface SectionNote {
  sectionId: string;
  title: string;
  overview: string;
  points: NotePoint[];
  mnemonics?: string[];
}

export interface KnowledgeNotesFile {
  meta?: {
    title?: string;
    version?: string;
    clozeSyntax?: string;
    description?: string;
  };
  sections: Record<string, SectionNote>;
}

export type AnswerSource =
  'practice' | 'exam' | 'wrong_book' | 'ebbinghaus' | 'multi_drill' | 'judge_drill' | 'bookmark';

export interface QuestionRecord {
  questionId: string;
  attempts: number;
  correctCount: number;
  wrongCount: number;
  consecutiveCorrect: number;
  inWrongBook: boolean;
  bookmarked: boolean;
  ebbinghausStage: number; // 0..6
  nextReviewAt: number | null;
  lastAttemptAt: number;
  lastCorrectAt?: number | null;
  lastWrongAt: number | null;
  lastResult: 'correct' | 'wrong';
  lastDurationSec?: number;
}

export interface MockExamChapterStat {
  chapterId: string;
  chapterTitle: string;
  total: number;
  correct: number;
  wrong: number;
  unanswered?: number;
}

export interface MockExamItemResult {
  questionId: string;
  userAnswer: string[];
  correctAnswer: string[];
  isCorrect: boolean;
  flagged: boolean;
  timeSpentSec: number;
}

export interface MockExamRecord {
  id: string;
  sourceLabel?: string;
  createdAt: number;
  durationUsedSec: number;
  totalLimitSec: number;
  singleTotal: number;
  singleCorrect: number;
  multipleTotal: number;
  multipleCorrect: number;
  score: number;
  maxScore: number;
  avgTimePerQuestionSec: number;
  chapterStats: MockExamChapterStat[];
  items: MockExamItemResult[];
}

export type ActiveTab = 'study' | 'mock' | 'review' | 'vault';
export type ThemeMode = 'light' | 'dark';

export * from './vault';

export type QuestionVote = 'gem' | 'trash';
export type QuestionValueTier = 'gem' | 'normal' | 'low';
export type QuestionValueReason =
  'consensus_trash' | 'negative_disc' | 'trivial' | 'consensus_gem' | 'high_disc';

export interface TelemetryTrap {
  key: string;
  kind: 'wrong' | 'missed';
  pct: number;
}

export interface QuestionTelemetryStat {
  n: number;
  accuracy: number;
  avgSec: number;
  optionDist: Record<string, number>;
  topTrap?: TelemetryTrap;
  valueScore?: number;
  valueTier?: QuestionValueTier;
  valueReason?: QuestionValueReason;
  gemCount?: number;
  trashCount?: number;
}

export interface TelemetryValueModelMeta {
  minAnswers: number;
  minVotes: number;
  readyQuestions: number;
  gemQuestions: number;
  lowValueQuestions: number;
}

export interface TelemetryStatsPayload {
  enabled?: boolean;
  needsSetup?: boolean;
  generatedAt: number;
  minSamples: number;
  valueModel?: TelemetryValueModelMeta;
  questions: Record<string, QuestionTelemetryStat>;
}

export interface TelemetryAnswerMeta {
  questionId: string;
  selected: string[];
  durationMs: number;
  attemptNumber: number;
  source: AnswerSource;
  optionChangedCount?: number;
  tabHidden?: boolean;
}

export interface TelemetryVoteMeta {
  questionId: string;
  vote: QuestionVote | 'none';
  durationMs?: number;
}

export interface BackupPayload {
  app: 'xigai-exam-prep';
  version: number;
  exportedAt: string;
  examDate: string;
  records: Record<string, QuestionRecord>;
  examHistory: MockExamRecord[];
  customNotes: Record<string, SectionNote>;
}
