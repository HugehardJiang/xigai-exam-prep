import { ArrowRightLeft, ExternalLink, X } from 'lucide-react';
import { AnimatePresence, MotionConfig, motion } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import bundledQuestionsRaw from './data/questions.json';
import vaultEncRaw from './data/vault.enc.json';
import { VAULT_ENABLED } from './config/features';
import { EASE_OUT } from './lib/motion';
import type {
  ActiveTab,
  BackupPayload,
  BankFilter,
  MockExamRecord,
  Question,
  QuestionBank,
  QuestionRecord,
  QuestionTelemetryStat,
  QuestionVote,
  SectionNote,
  TelemetryAnswerMeta,
  TelemetryValueModelMeta,
  ThemeMode,
  VaultEnvelope,
  VaultPayload,
  WrongBookMode,
} from './types';
import { fetchExternalNotes, getBundledNotes } from './utils/notesLoader';
import { buildQuickSprintQuestions, dedupeStudyQuestions } from './utils/questionUtils';
import { playMilestoneSound, playSoftClick } from './utils/sound';
import {
  fetchTelemetryStatsPayload,
  loadTelemetryEnabled,
  saveTelemetryEnabled,
  telemetryCollector,
} from './utils/telemetry';
import {
  type DailyStats,
  EBBINGHAUS_INTERVALS_MS,
  type FontScale,
  NEW_SIZHENG_URL,
  QQ_GROUP_NUMBER,
  STORAGE_KEYS,
  applyAnswerRecord,
  clearVaultKey,
  isDueForEbbinghaus,
  loadActiveBank,
  loadAutoAdvance,
  loadCommunityPromptSeen,
  loadCustomNotes,
  loadDailyStats,
  loadDedupeEnabled,
  loadExamDate,
  loadExamHistory,
  loadFontScale,
  loadLastSection,
  loadMasteredPoints,
  loadMigrationNoticeSeen,
  loadOnboardingSeen,
  loadQuestionVotes,
  loadRecords,
  loadSectionCursors,
  loadSkipLowValue,
  loadSoundEnabled,
  loadTheme,
  loadVaultKey,
  loadWrongBookMode,
  loadZenMode,
  onStorageError,
  recordDailyActivity,
  saveActiveBank,
  saveAutoAdvance,
  saveCommunityPromptSeen,
  saveCustomNotes,
  saveDailyStats,
  saveDedupeEnabled,
  saveExamDate,
  saveExamHistory,
  saveFontScale,
  saveLastSection,
  saveMasteredPoints,
  saveMigrationNoticeSeen,
  saveOnboardingSeen,
  saveQuestionVotes,
  saveRecords,
  saveSectionCursors,
  saveSkipLowValue,
  saveSoundEnabled,
  saveTheme,
  saveVaultKey,
  saveWrongBookMode,
  saveZenMode,
  toggleBookmarkRecord,
} from './utils/storage';
import { decryptVaultWithPasscode, decryptVaultWithRawKey } from './utils/vaultCrypto';
import { BackupModal } from './components/BackupModal';
import { CloudSyncModal } from './components/CloudSyncModal';
import { CommunityModal } from './components/CommunityModal';
import { MigrationModal } from './components/MigrationModal';
import { BuugooLogo, Drawer, StatusPill } from './components/bui';
import { ConfettiBurst } from './components/ConfettiBurst';
import { HeaderToolsPopover, LeftFocusDock } from './components/FocusToolsDock';
import { Header } from './components/Header';
import {
  LearningRadarPanel,
  type SessionStats,
  type StudySubMode,
} from './components/LearningRadarPanel';
import { MockExamModule } from './components/MockExamModule';
import { OnboardingTour, type TourStepId } from './components/OnboardingTour';
import { PracticeView } from './components/PracticeView';
import type { GradedState } from './components/practice/PracticeFeedback';
import { ReviewModule } from './components/ReviewModule';
import { SearchModal } from './components/SearchModal';
import { SplashScreen } from './components/SplashScreen';
import { StudyModule } from './components/StudyModule';
import { TelemetrySetupModal } from './components/TelemetrySetupModal';
import { VaultModule } from './components/VaultModule';
import { VaultUnlockModal } from './components/VaultUnlockModal';
import { useConfigureFocusTools } from './hooks/useFocusTools';
import { prefersReducedMotion } from './lib/motion';

const questionBank = bundledQuestionsRaw as QuestionBank;
const vaultEnvelope = vaultEncRaw as VaultEnvelope;
const GOAL_CYCLE = [20, 30, 50, 80] as const;
const FONT_SCALE_CYCLE: FontScale[] = ['normal', 'large', 'xlarge'];
const FONT_SCALE_TEXT: Record<FontScale, string> = {
  normal: '标准 (A)',
  large: '偏大 (A+)',
  xlarge: '大号 (A++)',
};

function getQueryParam(key: string): string | null {
  try {
    return new URLSearchParams(window.location.search).get(key);
  } catch {
    return null;
  }
}

function getInitialTab(): ActiveTab {
  if (getQueryParam('tour') === '1') return 'study';
  const param = getQueryParam('tab');
  if (param === 'study' || param === 'mock' || param === 'review') return param;
  return 'study';
}

function getInitialTheme(): ThemeMode {
  const param = getQueryParam('theme');
  if (param === 'light' || param === 'dark') return param;
  return loadTheme();
}

function shouldShowSplashOnBoot(): boolean {
  const param = getQueryParam('splash');
  if (param === '0') return false;
  if (param === '1') return true;
  try {
    return sessionStorage.getItem('xigai_splash_seen') !== '1';
  } catch {
    return false;
  }
}

export default function App() {
  const [showSplash, setShowSplash] = useState<boolean>(() => shouldShowSplashOnBoot());
  const [activeTab, setActiveTab] = useState<ActiveTab>(() => getInitialTab());
  const [activeBank, setActiveBank] = useState<BankFilter>(() => {
    const loaded = loadActiveBank('all');
    if (loaded === 'all' || questionBank.banks.some((b) => b.id === loaded)) {
      return loaded;
    }
    return 'all';
  });
  const [dedupeEnabled, setDedupeEnabled] = useState<boolean>(() => loadDedupeEnabled());
  const [autoAdvance, setAutoAdvance] = useState<boolean>(() => loadAutoAdvance());
  const [theme, setTheme] = useState<ThemeMode>(() => getInitialTheme());
  const [soundEnabled, setSoundEnabled] = useState<boolean>(() => loadSoundEnabled());
  const [examDate, setExamDate] = useState<string>(() => loadExamDate());
  const firstSectionId = questionBank.chapters[0]?.sections[0]?.id ?? 'ch0-s1';
  const [selectedSectionId, setSelectedSectionId] = useState<string>(() =>
    getQueryParam('tour') === '1' ? firstSectionId : loadLastSection(firstSectionId),
  );

  const [records, setRecords] = useState<Record<string, QuestionRecord>>(() => loadRecords());
  const recordsRef = useRef(records);

  const [dailyStats, setDailyStats] = useState<DailyStats>(() => loadDailyStats());
  const dailyStatsRef = useRef(dailyStats);

  useEffect(() => {
    recordsRef.current = records;
  }, [records]);

  useEffect(() => {
    dailyStatsRef.current = dailyStats;
  }, [dailyStats]);

  const [nowTs, setNowTs] = useState<number>(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNowTs(Date.now()), 30000);
    return () => window.clearInterval(id);
  }, []);

  const [masteredPoints, setMasteredPoints] = useState<Record<string, boolean>>(() =>
    loadMasteredPoints(),
  );
  const [sectionCursors, setSectionCursors] = useState<Record<string, string>>(() =>
    loadSectionCursors(),
  );

  const [examHistory, setExamHistory] = useState<MockExamRecord[]>(() => loadExamHistory());
  const [baseNotes, setBaseNotes] = useState<Record<string, SectionNote>>(() => getBundledNotes());
  const [customNotes, setCustomNotes] = useState<Record<string, SectionNote>>(() =>
    loadCustomNotes(),
  );

  const [backupModalOpen, setBackupModalOpen] = useState(false);
  const [searchModalOpen, setSearchModalOpen] = useState(false);
  const [searchDrill, setSearchDrill] = useState<{
    title: string;
    exitLabel?: string;
    questions: Question[];
  } | null>(null);
  const [studyViewMode, setStudyViewMode] = useState<'notes' | 'practice'>('notes');
  const [studySprintActive, setStudySprintActive] = useState(false);
  const [radarDrawerOpen, setRadarDrawerOpen] = useState(false);
  const [zenMode, setZenMode] = useState<boolean>(() => loadZenMode());
  const [fontScale, setFontScale] = useState<FontScale>(() => loadFontScale());
  const [sessionStats, setSessionStats] = useState<SessionStats>({
    answered: 0,
    correct: 0,
    streak: 0,
  });
  const [highlightPointId, setHighlightPointId] = useState<string | null>(null);
  const highlightTimerRef = useRef<number | null>(null);
  const [confettiTrigger, setConfettiTrigger] = useState(0);
  const [toast, setToast] = useState<string | null>(null);
  const [telemetryEnabled, setTelemetryEnabled] = useState<boolean>(() => loadTelemetryEnabled());
  const [telemetryMap, setTelemetryMap] = useState<Record<string, QuestionTelemetryStat>>({});
  const [telemetryValueModel, setTelemetryValueModel] = useState<
    TelemetryValueModelMeta | undefined
  >(undefined);
  const [questionVotes, setQuestionVotes] = useState<Record<string, QuestionVote>>(() =>
    loadQuestionVotes(),
  );
  const [skipLowValue, setSkipLowValue] = useState<boolean>(() => loadSkipLowValue());
  const [wrongBookMode, setWrongBookMode] = useState<WrongBookMode>(() => loadWrongBookMode());
  const wrongBookModeRef = useRef<WrongBookMode>(wrongBookMode);
  const [setupModalOpen, setSetupModalOpen] = useState(false);
  const setupPromptedRef = useRef(false);
  const [onboardingOpen, setOnboardingOpen] = useState<boolean>(() => {
    if (getQueryParam('tour') === '1') return true;
    if (loadOnboardingSeen()) return false;
    const hasPriorProgress = Object.keys(records).length > 0 || examHistory.length > 0;
    if (hasPriorProgress) {
      saveOnboardingSeen(true);
      return false;
    }
    return true;
  });
  const [tourStep, setTourStep] = useState<TourStepId>('cloze-toggle');
  const [tourResetNonce, setTourResetNonce] = useState(0);
  const tourTimerRef = useRef<number | null>(null);
  const preTourSnapshotRef = useRef<{
    activeTab: ActiveTab;
    selectedSectionId: string;
    studyViewMode: 'notes' | 'practice';
    zenMode: boolean;
  } | null>(null);
  const [vaultData, setVaultData] = useState<VaultPayload | null>(null);
  const [vaultModalOpen, setVaultModalOpen] = useState(false);
  const [cloudSyncModalOpen, setCloudSyncModalOpen] = useState(false);
  const [communitySeen, setCommunitySeen] = useState<boolean>(() => loadCommunityPromptSeen());
  const [communityManualOpen, setCommunityManualOpen] = useState(false);
  const [migrationSeen, setMigrationSeen] = useState<boolean>(() => loadMigrationNoticeSeen());
  const [migrationWasUnseenAtBoot] = useState<boolean>(() => !loadMigrationNoticeSeen());
  const [migrationManualOpen, setMigrationManualOpen] = useState(false);
  const [migrationBannerDismissed, setMigrationBannerDismissed] = useState(false);

  useEffect(() => {
    if (!VAULT_ENABLED) return;
    const savedKey = loadVaultKey();
    if (!savedKey) return;
    let cancelled = false;
    decryptVaultWithRawKey(vaultEnvelope, savedKey)
      .then((payload) => {
        if (!cancelled) setVaultData(payload);
      })
      .catch(() => {
        clearVaultKey();
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'dark') {
      root.classList.add('dark');
      root.style.colorScheme = 'dark';
    } else {
      root.classList.remove('dark');
      root.style.colorScheme = 'light';
    }
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute('content', theme === 'dark' ? '#000000' : '#FFFFFF');
    }
    saveTheme(theme);
  }, [theme]);

  useEffect(() => {
    document.documentElement.dataset.fontScale = fontScale;
  }, [fontScale]);

  useEffect(() => {
    let cancelled = false;
    const run = () => {
      fetchExternalNotes().then((ext) => {
        if (!cancelled && ext) setBaseNotes(ext);
      });
    };

    if (typeof window !== 'undefined' && typeof window.requestIdleCallback === 'function') {
      const idleId = window.requestIdleCallback(run, { timeout: 2500 });
      return () => {
        cancelled = true;
        window.cancelIdleCallback(idleId);
      };
    }

    const timerId = globalThis.setTimeout(run, 1500);
    return () => {
      cancelled = true;
      globalThis.clearTimeout(timerId);
    };
  }, []);

  useEffect(() => {
    telemetryCollector.setEnabled(telemetryEnabled);
  }, [telemetryEnabled]);

  useEffect(() => {
    return telemetryCollector.bindLifecycle();
  }, []);

  useEffect(() => {
    let cancelled = false;
    const loadStats = () => {
      fetchTelemetryStatsPayload().then((res) => {
        if (cancelled || !res) return;
        setTelemetryMap(res.questions);
        if (res.valueModel) setTelemetryValueModel(res.valueModel);
        if (res.needsSetup && !setupPromptedRef.current) {
          setupPromptedRef.current = true;
          setSetupModalOpen(true);
        }
      });
    };
    const initTimer = window.setTimeout(loadStats, 1600);
    const intervalId = window.setInterval(loadStats, 5 * 60_000);
    return () => {
      cancelled = true;
      window.clearTimeout(initTimer);
      window.clearInterval(intervalId);
    };
  }, []);

  // Global Cmd+K / Ctrl+K shortcut for search modal
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setSearchModalOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const daysLeft = useMemo(() => {
    const [y, m, d] = examDate.split('-').map(Number);
    if (!y || !m || !d) return null;
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const target = new Date(y, m - 1, d).getTime();
    return Math.ceil((target - today) / (1000 * 60 * 60 * 24));
  }, [examDate]);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((cur) => (cur === msg ? null : cur));
    }, 3200);
  }, []);

  // Warn user (throttled) if localStorage fails (quota exceeded / restricted mode)
  const lastStorageWarnRef = useRef(0);
  useEffect(() => {
    return onStorageError(({ reason }) => {
      const now = Date.now();
      if (now - lastStorageWarnRef.current < 10000) return;
      lastStorageWarnRef.current = now;
      notify(
        reason === 'quota'
          ? '浏览器本地存储空间已满，本次进度未保存，建议立即导出 JSON 备份'
          : '浏览器限制写入本地存储（如无痕模式），建议随时导出 JSON 备份',
      );
    });
  }, [notify]);

  // Cross-tab state sync via storage event
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (!e.key) return;
      switch (e.key) {
        case STORAGE_KEYS.RECORDS: {
          const next = loadRecords();
          recordsRef.current = next;
          setRecords(next);
          setNowTs(Date.now());
          break;
        }
        case STORAGE_KEYS.EXAM_HISTORY:
          setExamHistory(loadExamHistory());
          break;
        case STORAGE_KEYS.CUSTOM_NOTES:
          setCustomNotes(loadCustomNotes());
          break;
        case STORAGE_KEYS.THEME:
          setTheme(loadTheme());
          break;
        case STORAGE_KEYS.EXAM_DATE:
          setExamDate(loadExamDate());
          break;
        case STORAGE_KEYS.DAILY_STATS: {
          const nextStats = loadDailyStats();
          dailyStatsRef.current = nextStats;
          setDailyStats(nextStats);
          break;
        }
        case STORAGE_KEYS.MASTERED_POINTS:
          setMasteredPoints(loadMasteredPoints());
          break;
        case STORAGE_KEYS.SOUND_ENABLED:
          setSoundEnabled(loadSoundEnabled());
          break;
        case STORAGE_KEYS.DEDUPE_ENABLED:
          setDedupeEnabled(loadDedupeEnabled());
          break;
        case STORAGE_KEYS.AUTO_ADVANCE:
          setAutoAdvance(loadAutoAdvance());
          break;
        case STORAGE_KEYS.SECTION_CURSORS:
          setSectionCursors(loadSectionCursors());
          break;
        case STORAGE_KEYS.ZEN_MODE:
          setZenMode(loadZenMode());
          break;
        case STORAGE_KEYS.FONT_SCALE:
          setFontScale(loadFontScale());
          break;
        case STORAGE_KEYS.WRONG_BOOK_MODE: {
          const nextMode = loadWrongBookMode();
          wrongBookModeRef.current = nextMode;
          setWrongBookMode(nextMode);
          break;
        }
      }
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const triggerCelebrate = useCallback(() => {
    setConfettiTrigger((n) => n + 1);
  }, []);

  const mergedNotes = useMemo(() => ({ ...baseNotes, ...customNotes }), [baseNotes, customNotes]);

  const dedupedAllQuestions = useMemo(
    () => dedupeStudyQuestions(questionBank.questions, questionBank.banks),
    [],
  );

  const studyQuestions = useMemo(() => {
    if (activeBank === 'all') {
      return dedupeEnabled ? dedupedAllQuestions : questionBank.questions;
    }
    return questionBank.questions.filter((q) => q.bankId === activeBank);
  }, [activeBank, dedupeEnabled, dedupedAllQuestions]);

  const handleChangeBank = useCallback((bank: BankFilter) => {
    setActiveBank(bank);
    saveActiveBank(bank);
  }, []);

  const handleToggleDedupe = useCallback(() => {
    setDedupeEnabled((prev) => {
      const next = !prev;
      saveDedupeEnabled(next);
      return next;
    });
  }, []);

  const handleToggleAutoAdvance = useCallback(() => {
    setAutoAdvance((prev) => {
      const next = !prev;
      saveAutoAdvance(next);
      notify(next ? '已开启单选/判断答对自动切下一题' : '已关闭自动连刷');
      return next;
    });
  }, [notify]);

  const handleUpdateSectionCursor = useCallback((sectionId: string, questionId: string) => {
    setSectionCursors((prev) => {
      if (prev[sectionId] === questionId) return prev;
      const next = { ...prev, [sectionId]: questionId };
      saveSectionCursors(next);
      return next;
    });
  }, []);

  const handleSelectSection = useCallback((sectionId: string) => {
    setSelectedSectionId(sectionId);
    saveLastSection(sectionId);
  }, []);

  const handleHighlightPoint = useCallback((pointId: string | null) => {
    if (highlightTimerRef.current !== null) {
      window.clearTimeout(highlightTimerRef.current);
      highlightTimerRef.current = null;
    }
    setHighlightPointId(pointId);
    if (pointId) {
      highlightTimerRef.current = window.setTimeout(() => {
        highlightTimerRef.current = null;
        setHighlightPointId((cur) => (cur === pointId ? null : cur));
      }, 2200);
    }
  }, []);

  useEffect(() => {
    return () => {
      if (highlightTimerRef.current !== null) {
        window.clearTimeout(highlightTimerRef.current);
      }
      if (tourTimerRef.current !== null) {
        window.clearTimeout(tourTimerRef.current);
      }
    };
  }, []);

  const handleJumpToNoteFromDrill = useCallback(
    (sectionId: string, pointId?: string) => {
      setSearchDrill(null);
      setActiveTab('study');
      setStudySprintActive(false);
      setStudyViewMode('notes');
      if (sectionId) {
        setSelectedSectionId(sectionId);
        saveLastSection(sectionId);
      }
      handleHighlightPoint(pointId ?? null);
    },
    [handleHighlightPoint],
  );

  const handleSelectNotePoint = useCallback(
    (pointId: string) => {
      setSearchDrill(null);
      setActiveTab('study');
      setStudySprintActive(false);
      setStudyViewMode('notes');
      handleHighlightPoint(pointId);
      window.setTimeout(() => {
        const el = document.getElementById(`note-point-${pointId}`);
        if (el) {
          el.scrollIntoView({
            behavior: prefersReducedMotion() ? 'auto' : 'smooth',
            block: 'center',
          });
        }
      }, 120);
    },
    [handleHighlightPoint],
  );

  const handleGlobalQuickSprint = useCallback(() => {
    const picked = buildQuickSprintQuestions(
      dedupedAllQuestions,
      recordsRef.current,
      Date.now(),
      10,
      telemetryMap,
    );
    setSearchDrill({
      title: '3 分钟智能快刷（精选 10 题）',
      exitLabel: '返回上一视图',
      questions: picked,
    });
  }, [dedupedAllQuestions, telemetryMap]);

  const handleToggleZenMode = useCallback(() => {
    playSoftClick(soundEnabled);
    setZenMode((prev) => {
      const next = !prev;
      saveZenMode(next);
      notify(next ? '已进入极简专注模式' : '已退出极简专注模式');
      return next;
    });
  }, [soundEnabled, notify]);

  const handleCycleFontScale = useCallback(() => {
    playSoftClick(soundEnabled);
    setFontScale((prev) => {
      const idx = FONT_SCALE_CYCLE.indexOf(prev);
      const next = FONT_SCALE_CYCLE[(idx + 1) % FONT_SCALE_CYCLE.length];
      saveFontScale(next);
      notify(`阅读字号已切换为：${FONT_SCALE_TEXT[next]}`);
      return next;
    });
  }, [soundEnabled, notify]);

  const handleSelectFontScale = useCallback(
    (next: FontScale) => {
      playSoftClick(soundEnabled);
      setFontScale(next);
      saveFontScale(next);
      notify(`阅读字号已切换为：${FONT_SCALE_TEXT[next]}`);
    },
    [soundEnabled, notify],
  );

  const handleJumpToWeakSection = useCallback((sectionId: string) => {
    setSearchDrill(null);
    setStudySprintActive(false);
    setActiveTab('study');
    setSelectedSectionId(sectionId);
    saveLastSection(sectionId);
    setStudyViewMode('practice');
    setHighlightPointId(null);
  }, []);

  const handleToggleSound = useCallback(() => {
    setSoundEnabled((prev) => {
      const next = !prev;
      saveSoundEnabled(next);
      if (next) playSoftClick(true);
      return next;
    });
  }, []);

  const handleCycleDailyGoal = useCallback(() => {
    playSoftClick(soundEnabled);
    setDailyStats((prev) => {
      const idx = GOAL_CYCLE.indexOf(prev.dailyGoal as (typeof GOAL_CYCLE)[number]);
      const nextGoal = GOAL_CYCLE[(idx + 1) % GOAL_CYCLE.length];
      const next = { ...prev, dailyGoal: nextGoal };
      dailyStatsRef.current = next;
      saveDailyStats(next);
      notify(`已将今日小目标调整为 ${nextGoal} 题`);
      return next;
    });
  }, [soundEnabled, notify]);

  const handleToggleMasteredPoint = useCallback((pointId: string) => {
    setMasteredPoints((prev) => {
      const next = { ...prev, [pointId]: !prev[pointId] };
      saveMasteredPoints(next);
      return next;
    });
  }, []);

  const handleRecordAnswer = useCallback(
    (questionId: string, isCorrect: boolean, durationSec: number, comboAfterAnswer = 0) => {
      const outcome = applyAnswerRecord(
        recordsRef.current,
        questionId,
        isCorrect,
        durationSec,
        Date.now(),
        wrongBookModeRef.current,
      );
      recordsRef.current = outcome.nextRecords;
      setRecords(outcome.nextRecords);
      saveRecords(outcome.nextRecords);

      const daily = recordDailyActivity(dailyStatsRef.current, isCorrect, comboAfterAnswer);
      dailyStatsRef.current = daily.nextStats;
      setDailyStats(daily.nextStats);
      saveDailyStats(daily.nextStats);
      setNowTs(Date.now());

      setSessionStats((prev) => ({
        answered: prev.answered + 1,
        correct: prev.correct + (isCorrect ? 1 : 0),
        streak: isCorrect ? prev.streak + 1 : 0,
      }));

      if (daily.justReachedDailyGoal) {
        triggerCelebrate();
        playMilestoneSound(soundEnabled);
        notify(`今日目标达成，已连续学习 ${daily.nextStats.streakDays} 天`);
      }

      return {
        removedFromWrongBook: outcome.removedFromWrongBook,
        awaitingSpacedConfirm: outcome.awaitingSpacedConfirm,
        spacedRemainingMin: outcome.spacedRemainingMin,
        record: outcome.record,
      };
    },
    [soundEnabled, triggerCelebrate, notify],
  );

  const handleToggleTelemetry = useCallback(() => {
    setTelemetryEnabled((prev) => {
      const next = !prev;
      saveTelemetryEnabled(next);
      telemetryCollector.setEnabled(next);
      notify(next ? '已开启匿名答题遥测' : '已关闭匿名答题遥测');
      return next;
    });
  }, [notify]);

  const handleTelemetryAnswer = useCallback((meta: TelemetryAnswerMeta) => {
    telemetryCollector.record({
      ...meta,
      attemptNumber: meta.attemptNumber || 1,
    });
  }, []);

  const handleVoteQuestion = useCallback(
    (questionId: string, vote: QuestionVote | 'none', graded: GradedState) => {
      playSoftClick(soundEnabled);
      setQuestionVotes((prev) => {
        const next = { ...prev };
        if (vote === 'none') {
          delete next[questionId];
        } else {
          next[questionId] = vote;
        }
        saveQuestionVotes(next);
        return next;
      });
      telemetryCollector.recordVote({
        questionId,
        vote,
        durationMs: Math.max(0, Math.round(graded.durationSec * 1000)),
      });
      notify(
        vote === 'gem'
          ? '已标记为绝世好题'
          : vote === 'trash'
            ? '已标记为垃圾题'
            : '已取消题目评价',
      );
    },
    [soundEnabled, notify],
  );

  const handleToggleSkipLowValue = useCallback(() => {
    setSkipLowValue((prev) => {
      const next = !prev;
      saveSkipLowValue(next);
      notify(next ? '已开启跳过低价值题' : '已显示本节全部题目');
      return next;
    });
  }, [notify]);

  const handleTelemetryExamAnswers = useCallback((items: TelemetryAnswerMeta[]) => {
    for (const meta of items) {
      const attempts = recordsRef.current[meta.questionId]?.attempts ?? 1;
      if (attempts !== 1) continue;
      telemetryCollector.record({
        ...meta,
        attemptNumber: 1,
      });
    }
    telemetryCollector.flush(false);
  }, []);

  const handleToggleBookmark = useCallback((questionId: string) => {
    setRecords((prev) => {
      const next = toggleBookmarkRecord(prev, questionId);
      recordsRef.current = next;
      saveRecords(next);
      return next;
    });
  }, []);

  const handleRemoveFromWrongBook = useCallback((questionId: string) => {
    setRecords((prev) => {
      const cur = prev[questionId];
      if (!cur) return prev;
      const next = {
        ...prev,
        [questionId]: { ...cur, inWrongBook: false },
      };
      recordsRef.current = next;
      saveRecords(next);
      return next;
    });
  }, []);

  const handleReturnToWrongBook = useCallback(
    (questionId: string) => {
      const now = Date.now();
      setRecords((prev) => {
        const cur = prev[questionId];
        if (!cur) return prev;
        const next = {
          ...prev,
          [questionId]: {
            ...cur,
            inWrongBook: true,
            consecutiveCorrect: 0,
            lastCorrectAt: null,
            ebbinghausStage: 0,
            nextReviewAt: now + EBBINGHAUS_INTERVALS_MS[0],
          },
        };
        recordsRef.current = next;
        saveRecords(next);
        return next;
      });
      notify('已放回「待攻克」队列');
    },
    [notify],
  );

  const handleChangeWrongBookMode = useCallback(
    (nextMode: WrongBookMode) => {
      wrongBookModeRef.current = nextMode;
      setWrongBookMode(nextMode);
      saveWrongBookMode(nextMode);
      notify(
        nextMode === 'spaced'
          ? '已切为「自动归档」：跨 30 分钟连对 2 次转入已掌握'
          : '已切为「手动掌握」：仅手动确认后才转入已掌握',
      );
    },
    [notify],
  );

  const handleFinishExam = useCallback((examRecord: MockExamRecord) => {
    setExamHistory((prev) => {
      const next = [examRecord, ...prev].slice(0, 30);
      saveExamHistory(next);
      return next;
    });

    const examNow = Date.now();
    const answeredItems = examRecord.items.filter((item) => item.userAnswer.length > 0);
    let next = recordsRef.current;
    let dStats = dailyStatsRef.current;
    for (const item of answeredItems) {
      const outcome = applyAnswerRecord(
        next,
        item.questionId,
        item.isCorrect,
        item.timeSpentSec,
        examNow,
        wrongBookModeRef.current,
      );
      next = outcome.nextRecords;
      dStats = recordDailyActivity(dStats, item.isCorrect, 0).nextStats;
    }
    recordsRef.current = next;
    setRecords(next);
    saveRecords(next);

    dailyStatsRef.current = dStats;
    setDailyStats(dStats);
    saveDailyStats(dStats);
    setNowTs(Date.now());

    setSessionStats((prev) => {
      let { answered, correct, streak } = prev;
      for (const item of answeredItems) {
        answered += 1;
        if (item.isCorrect) {
          correct += 1;
          streak += 1;
        } else {
          streak = 0;
        }
      }
      return { answered, correct, streak };
    });
  }, []);

  const handleRestoreBackup = useCallback((payload: BackupPayload) => {
    recordsRef.current = payload.records;
    setRecords(payload.records);
    saveRecords(payload.records);
    setExamHistory(payload.examHistory);
    saveExamHistory(payload.examHistory);
    setCustomNotes(payload.customNotes);
    saveCustomNotes(payload.customNotes);
    setExamDate(payload.examDate);
    saveExamDate(payload.examDate);
    setNowTs(Date.now());
  }, []);

  const handleSaveCustomSectionNote = useCallback((sectionId: string, note: SectionNote) => {
    setCustomNotes((prev) => {
      const next = { ...prev, [sectionId]: note };
      saveCustomNotes(next);
      return next;
    });
  }, []);

  const handleImportNotesJson = useCallback((sections: Record<string, SectionNote>) => {
    setCustomNotes((prev) => {
      const next = { ...prev, ...sections };
      saveCustomNotes(next);
      return next;
    });
  }, []);

  const handleResetCustomNotes = useCallback(() => {
    setCustomNotes({});
    saveCustomNotes({});
  }, []);

  const handleResetAllProgress = useCallback(() => {
    recordsRef.current = {};
    setRecords({});
    saveRecords({});
    setExamHistory([]);
    saveExamHistory([]);
    setNowTs(Date.now());
  }, []);

  const { wrongBookCount, dueReviewCount, redListCount, bookmarkCount } = useMemo(() => {
    let wrong = 0;
    let due = 0;
    let red = 0;
    let bookmarked = 0;
    for (const q of questionBank.questions) {
      const r = records[q.id];
      if (!r) continue;
      if (r.inWrongBook) {
        wrong += 1;
        if (r.wrongCount >= 2) red += 1;
      }
      if (isDueForEbbinghaus(r, nowTs)) due += 1;
      if (r.bookmarked) bookmarked += 1;
    }
    return {
      wrongBookCount: wrong,
      dueReviewCount: due,
      redListCount: red,
      bookmarkCount: bookmarked,
    };
  }, [records, nowTs]);

  const masteredQuestionsCount = useMemo(() => {
    let count = 0;
    for (const q of dedupedAllQuestions) {
      if (records[q.id]?.lastResult === 'correct') count += 1;
    }
    return count;
  }, [dedupedAllQuestions, records]);

  const studySubMode: StudySubMode = studySprintActive ? 'sprint' : studyViewMode;
  const focusToolsRuntime = useMemo(
    () => ({ soundEnabled, onNotify: notify }),
    [soundEnabled, notify],
  );
  useConfigureFocusTools(focusToolsRuntime);

  const radarSessionAccuracy =
    sessionStats.answered > 0
      ? Math.round((sessionStats.correct / sessionStats.answered) * 100)
      : null;

  const tourActive = onboardingOpen && !showSplash && !setupModalOpen;

  const clearTourTimer = useCallback(() => {
    if (tourTimerRef.current !== null) {
      window.clearTimeout(tourTimerRef.current);
      tourTimerRef.current = null;
    }
  }, []);

  const scheduleTourStep = useCallback(
    (nextStep: TourStepId, delayMs: number) => {
      clearTourTimer();
      tourTimerRef.current = window.setTimeout(() => {
        tourTimerRef.current = null;
        setTourStep(nextStep);
      }, delayMs);
    },
    [clearTourTimer],
  );

  const finishTour = useCallback(
    (completed: boolean) => {
      clearTourTimer();
      saveOnboardingSeen(true);
      setOnboardingOpen(false);
      setRadarDrawerOpen(false);
      setTourResetNonce((n) => n + 1);
      setTourStep('cloze-toggle');

      const snapshot = preTourSnapshotRef.current;
      preTourSnapshotRef.current = null;
      if (snapshot) {
        setActiveTab(snapshot.activeTab);
        setSelectedSectionId(snapshot.selectedSectionId);
        setStudyViewMode(snapshot.studyViewMode);
        setZenMode(snapshot.zenMode);
      } else {
        setActiveTab('study');
        setSelectedSectionId(firstSectionId);
        setStudyViewMode('notes');
      }

      if (completed) {
        playMilestoneSound(soundEnabled);
        notify('新手引导完成，开始高效备考！');
      }
    },
    [clearTourTimer, firstSectionId, soundEnabled, notify],
  );

  const handleSkipOnboarding = useCallback(() => finishTour(false), [finishTour]);
  const handleCompleteOnboarding = useCallback(() => finishTour(true), [finishTour]);

  const handleOpenRadar = useCallback(() => {
    const nextOpen = !radarDrawerOpen;
    if (nextOpen && tourActive && tourStep === 'open-radar') {
      scheduleTourStep('radar-opened', 260);
    }
    setRadarDrawerOpen(nextOpen);
  }, [radarDrawerOpen, tourActive, tourStep, scheduleTourStep]);

  const handleCloseRadarDrawer = useCallback(() => {
    if (tourActive && tourStep === 'radar-opened') {
      finishTour(true);
      return;
    }
    setRadarDrawerOpen(false);
  }, [tourActive, tourStep, finishTour]);

  const handleTourClozeModeChange = useCallback(
    (enabled: boolean) => {
      if (tourActive && tourStep === 'cloze-toggle' && enabled) {
        scheduleTourStep('cloze-reveal', 180);
      }
    },
    [tourActive, tourStep, scheduleTourStep],
  );

  const handleTourClozeRevealed = useCallback(() => {
    if (tourActive && tourStep === 'cloze-reveal') {
      scheduleTourStep('start-practice', 480);
    }
  }, [tourActive, tourStep, scheduleTourStep]);

  const handleStudyViewModeChange = useCallback(
    (nextMode: 'notes' | 'practice') => {
      setStudyViewMode(nextMode);
      if (tourActive && tourStep === 'start-practice' && nextMode === 'practice') {
        scheduleTourStep('practice-answer', 200);
      }
    },
    [tourActive, tourStep, scheduleTourStep],
  );

  const handleTourAdvance = useCallback(() => {
    if (!tourActive) return;
    if (tourStep === 'practice-feedback') {
      clearTourTimer();
      setTourStep('open-radar');
    } else if (tourStep === 'radar-opened') {
      finishTour(true);
    } else {
      const order: TourStepId[] = [
        'cloze-toggle',
        'cloze-reveal',
        'start-practice',
        'practice-answer',
        'practice-feedback',
        'open-radar',
        'radar-opened',
      ];
      const idx = order.indexOf(tourStep);
      if (idx >= 0 && idx < order.length - 1) {
        setTourStep(order[idx + 1]);
      }
    }
  }, [tourActive, tourStep, clearTourTimer, finishTour]);

  const handleTourRecordAnswer = useCallback(
    (questionId: string, isCorrect: boolean, durationSec: number) => {
      if (tourStep === 'practice-answer') {
        scheduleTourStep('practice-feedback', 280);
      }
      const outcome = applyAnswerRecord({}, questionId, isCorrect, durationSec);
      return {
        removedFromWrongBook: outcome.removedFromWrongBook,
        awaitingSpacedConfirm: outcome.awaitingSpacedConfirm,
        spacedRemainingMin: outcome.spacedRemainingMin,
        record: outcome.record,
      };
    },
    [tourStep, scheduleTourStep],
  );
  const handleFinishSplash = useCallback(() => setShowSplash(false), []);
  const handleToggleTheme = useCallback(
    () => setTheme((t) => (t === 'light' ? 'dark' : 'light')),
    [],
  );
  const handleTabChange = useCallback((tab: ActiveTab) => {
    setSearchDrill(null);
    setStudySprintActive(false);
    setActiveTab(tab);
    if (typeof window !== 'undefined' && window.scrollY > 0) {
      window.scrollTo({ top: 0, behavior: 'instant' });
    }
  }, []);
  const handleChangeExamDate = useCallback((d: string) => {
    setExamDate(d);
    saveExamDate(d);
  }, []);
  const handleOpenSearchModal = useCallback(() => setSearchModalOpen(true), []);
  const handleCloseSearchModal = useCallback(() => setSearchModalOpen(false), []);
  const handleOpenBackupModal = useCallback(() => setBackupModalOpen(true), []);
  const handleCloseBackupModal = useCallback(() => setBackupModalOpen(false), []);
  const handleRestartOnboarding = useCallback(() => {
    clearTourTimer();
    preTourSnapshotRef.current = {
      activeTab,
      selectedSectionId,
      studyViewMode,
      zenMode,
    };
    setShowSplash(false);
    setBackupModalOpen(false);
    setSearchModalOpen(false);
    setSearchDrill(null);
    setRadarDrawerOpen(false);
    setZenMode(false);
    setActiveTab('study');
    setStudySprintActive(false);
    setSelectedSectionId(firstSectionId);
    setStudyViewMode('notes');
    setTourStep('cloze-toggle');
    setTourResetNonce((n) => n + 1);
    setOnboardingOpen(true);
  }, [clearTourTimer, activeTab, selectedSectionId, studyViewMode, zenMode, firstSectionId]);
  const handleExitSearchDrill = useCallback(() => setSearchDrill(null), []);
  const handleStartSearchDrill = useCallback(
    (title: string, qs: Question[]) => setSearchDrill({ title, questions: qs }),
    [],
  );

  const handleSecretTrigger = useCallback(() => {
    if (!VAULT_ENABLED) return;
    if (vaultData) {
      setSearchDrill(null);
      setActiveTab('vault');
      return;
    }
    setVaultModalOpen(true);
  }, [vaultData]);

  const handleUnlockVault = useCallback(
    async (passcode: string) => {
      if (!VAULT_ENABLED) return;
      const { payload, rawKeyB64 } = await decryptVaultWithPasscode(vaultEnvelope, passcode);
      saveVaultKey(rawKeyB64);
      setVaultData(payload);
      setSearchDrill(null);
      setActiveTab('vault');
      playMilestoneSound(soundEnabled);
      notify('私密冲刺资料已解锁');
      window.setTimeout(() => {
        setVaultModalOpen(false);
      }, 520);
    },
    [soundEnabled, notify],
  );

  const handleOpenCloudSync = useCallback(() => {
    setBackupModalOpen(false);
    setCloudSyncModalOpen(true);
  }, []);

  const handleCloseCloudSync = useCallback(() => {
    setCloudSyncModalOpen(false);
  }, []);

  const handleBackFromCloudSync = useCallback(() => {
    setCloudSyncModalOpen(false);
    setBackupModalOpen(true);
  }, []);

  const migrationAutoOpen =
    !migrationSeen &&
    !showSplash &&
    !onboardingOpen &&
    !setupModalOpen &&
    !vaultModalOpen &&
    !backupModalOpen &&
    !cloudSyncModalOpen &&
    !searchModalOpen &&
    getQueryParam('tour') !== '1';

  const migrationModalOpen = migrationManualOpen || migrationAutoOpen;

  const handleCloseMigrationModal = useCallback(() => {
    saveMigrationNoticeSeen(true);
    setMigrationSeen(true);
    setMigrationManualOpen(false);
  }, []);

  const handleOpenMigrationModal = useCallback(() => {
    playSoftClick(soundEnabled);
    setMigrationManualOpen(true);
  }, [soundEnabled]);

  const communityAutoOpen =
    !communitySeen &&
    !migrationWasUnseenAtBoot &&
    !migrationModalOpen &&
    !showSplash &&
    !onboardingOpen &&
    !setupModalOpen &&
    !vaultModalOpen &&
    !backupModalOpen &&
    !cloudSyncModalOpen &&
    !searchModalOpen &&
    getQueryParam('tour') !== '1';

  const communityModalOpen = communityManualOpen || communityAutoOpen;

  const handlePersistCommunitySeen = useCallback(() => {
    saveCommunityPromptSeen(true);
  }, []);

  const handleCloseCommunityModal = useCallback(() => {
    saveCommunityPromptSeen(true);
    setCommunitySeen(true);
    setCommunityManualOpen(false);
  }, []);

  const handleOpenCommunityModal = useCallback(() => {
    playSoftClick(soundEnabled);
    setCommunityManualOpen(true);
  }, [soundEnabled]);

  const handleLockVault = useCallback(() => {
    clearVaultKey();
    setVaultData(null);
    setActiveTab((cur) => (cur === 'vault' ? 'study' : cur));
    notify('私密资料已上锁隐藏');
  }, [notify]);

  const currentSectionNote = mergedNotes[selectedSectionId];

  const radarSharedProps = useMemo(
    () => ({
      activeTab,
      isSearchDrill: Boolean(searchDrill),
      studySubMode,
      sessionStats,
      chapters: questionBank.chapters,
      questions: dedupedAllQuestions,
      records,
      masteredQuestionsCount,
      totalQuestionsCount: dedupedAllQuestions.length,
      wrongBookCount,
      dueReviewCount,
      redListCount,
      bookmarkCount,
      currentNote: currentSectionNote,
      masteredPoints,
      onJumpToWeakSection: handleJumpToWeakSection,
      onSelectNotePoint: handleSelectNotePoint,
    }),
    [
      activeTab,
      searchDrill,
      studySubMode,
      sessionStats,
      dedupedAllQuestions,
      records,
      masteredQuestionsCount,
      wrongBookCount,
      dueReviewCount,
      redListCount,
      bookmarkCount,
      currentSectionNote,
      masteredPoints,
      handleJumpToWeakSection,
      handleSelectNotePoint,
    ],
  );

  const toolsSlot = useMemo(
    () => (
      <HeaderToolsPopover
        zenMode={zenMode}
        fontScale={fontScale}
        isSprintActive={Boolean(searchDrill) || studySubMode === 'sprint'}
        onToggleZenMode={handleToggleZenMode}
        onSelectFontScale={handleSelectFontScale}
        onQuickSprint={handleGlobalQuickSprint}
      />
    ),
    [
      zenMode,
      fontScale,
      searchDrill,
      studySubMode,
      handleToggleZenMode,
      handleSelectFontScale,
      handleGlobalQuickSprint,
    ],
  );

  return (
    <MotionConfig reducedMotion="user">
      <div className="relative min-h-screen bg-white text-zinc-950 transition-colors duration-150 dark:bg-zinc-950 dark:text-zinc-50">
        {showSplash && (
          <SplashScreen
            daysLeft={daysLeft}
            streakDays={dailyStats.streakDays}
            onFinish={handleFinishSplash}
          />
        )}

        <div
          className={`transition-opacity duration-300 ${showSplash ? 'opacity-95' : 'opacity-100'}`}
        >
          <Header
            activeTab={activeTab}
            onTabChange={handleTabChange}
            theme={theme}
            onToggleTheme={handleToggleTheme}
            soundEnabled={soundEnabled}
            onToggleSound={handleToggleSound}
            examDate={examDate}
            onChangeExamDate={handleChangeExamDate}
            wrongBookCount={wrongBookCount}
            dueReviewCount={dueReviewCount}
            onOpenSearchModal={handleOpenSearchModal}
            onOpenBackupModal={handleOpenBackupModal}
            toolsSlot={toolsSlot}
            radarOpen={radarDrawerOpen}
            radarSessionAccuracy={radarSessionAccuracy}
            onOpenRadar={handleOpenRadar}
            vaultUnlocked={VAULT_ENABLED && Boolean(vaultData)}
            onSecretTrigger={VAULT_ENABLED ? handleSecretTrigger : undefined}
          />

          {!zenMode && !searchDrill && !migrationBannerDismissed && (
            <div
              role="region"
              aria-label="新站迁移提示"
              className="border-b border-amber-200/80 bg-amber-50/85 dark:border-amber-500/20 dark:bg-amber-950/30"
            >
              <div className="mx-auto flex max-w-[1380px] flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs text-amber-950 sm:px-6 dark:text-amber-100">
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  <ArrowRightLeft
                    aria-hidden="true"
                    className="size-3.5 shrink-0 text-amber-700 dark:text-amber-300"
                  />
                  <span className="truncate">
                    习概与马原已合并升级至新站「布谷思政通」，当前独立站可继续使用但不再更新
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <button
                    type="button"
                    onClick={handleOpenMigrationModal}
                    className="inline-flex h-6 cursor-pointer items-center rounded-full border border-amber-300/90 bg-white/90 px-2.5 text-[11px] font-medium text-amber-950 transition-colors duration-150 hover:bg-amber-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 dark:border-amber-500/30 dark:bg-zinc-900/90 dark:text-amber-100 dark:hover:bg-amber-900/40"
                  >
                    生成转移码
                  </button>
                  <a
                    href={NEW_SIZHENG_URL}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex h-6 items-center gap-1 rounded-full bg-zinc-900 px-2.5 text-[11px] font-medium text-white transition-colors duration-150 hover:bg-zinc-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-400 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-200"
                  >
                    <span>前往新站</span>
                    <ExternalLink aria-hidden="true" className="size-3" />
                  </a>
                  <button
                    type="button"
                    onClick={() => setMigrationBannerDismissed(true)}
                    aria-label="暂时收起迁移提示"
                    className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-amber-800/70 transition-colors duration-150 hover:bg-amber-200/60 hover:text-amber-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 dark:text-amber-200/70 dark:hover:bg-amber-900/40 dark:hover:text-amber-100"
                  >
                    <X aria-hidden="true" className="size-3.5" />
                  </button>
                </div>
              </div>
            </div>
          )}

          <main className="pb-12">
            {searchDrill ? (
              <div className="animate-page-in mx-auto max-w-3xl px-2.5 py-4 sm:px-6 sm:py-6">
                <PracticeView
                  title={searchDrill.title}
                  questions={searchDrill.questions}
                  records={records}
                  notesMap={mergedNotes}
                  telemetryMap={telemetryMap}
                  questionVotes={tourActive ? undefined : questionVotes}
                  telemetryEnabled={telemetryEnabled}
                  source="practice"
                  soundEnabled={soundEnabled}
                  autoAdvance={autoAdvance}
                  onToggleAutoAdvance={handleToggleAutoAdvance}
                  onCelebrate={triggerCelebrate}
                  onRecordAnswer={handleRecordAnswer}
                  onTelemetryAnswer={handleTelemetryAnswer}
                  onVoteQuestion={tourActive ? undefined : handleVoteQuestion}
                  onToggleBookmark={handleToggleBookmark}
                  onJumpToNote={handleJumpToNoteFromDrill}
                  exitLabel={searchDrill.exitLabel ?? '结束搜题专练'}
                  onExit={handleExitSearchDrill}
                />
              </div>
            ) : (
              <div key={activeTab} className="animate-page-in">
                {activeTab === 'study' && (
                  <StudyModule
                    chapters={questionBank.chapters}
                    banks={questionBank.banks}
                    activeBank={activeBank}
                    onChangeBank={handleChangeBank}
                    dedupeEnabled={dedupeEnabled}
                    onToggleDedupe={handleToggleDedupe}
                    rawAllCount={questionBank.questions.length}
                    dedupedAllCount={dedupedAllQuestions.length}
                    questions={studyQuestions}
                    allQuestions={dedupedAllQuestions}
                    notesMap={mergedNotes}
                    telemetryMap={telemetryMap}
                    telemetryValueModel={telemetryValueModel}
                    telemetryEnabled={telemetryEnabled}
                    questionVotes={tourActive ? undefined : questionVotes}
                    skipLowValue={skipLowValue}
                    onToggleSkipLowValue={handleToggleSkipLowValue}
                    records={records}
                    dailyStats={dailyStats}
                    masteredPoints={masteredPoints}
                    soundEnabled={soundEnabled}
                    autoAdvance={autoAdvance}
                    onToggleAutoAdvance={handleToggleAutoAdvance}
                    sectionCursors={sectionCursors}
                    onUpdateSectionCursor={handleUpdateSectionCursor}
                    onCycleDailyGoal={handleCycleDailyGoal}
                    onToggleMasteredPoint={handleToggleMasteredPoint}
                    onCelebrate={triggerCelebrate}
                    selectedSectionId={selectedSectionId}
                    onSelectSection={handleSelectSection}
                    viewMode={studyViewMode}
                    onChangeViewMode={handleStudyViewModeChange}
                    highlightPointId={highlightPointId}
                    onHighlightPoint={handleHighlightPoint}
                    onSprintActiveChange={setStudySprintActive}
                    zenMode={zenMode}
                    onExitZenMode={handleToggleZenMode}
                    tourActive={tourActive}
                    tourResetNonce={tourResetNonce}
                    onTourClozeModeChange={handleTourClozeModeChange}
                    onTourClozeRevealed={handleTourClozeRevealed}
                    onRecordAnswer={tourActive ? handleTourRecordAnswer : handleRecordAnswer}
                    onTelemetryAnswer={tourActive ? undefined : handleTelemetryAnswer}
                    onVoteQuestion={tourActive ? undefined : handleVoteQuestion}
                    onToggleBookmark={handleToggleBookmark}
                  />
                )}

                {activeTab === 'mock' && (
                  <MockExamModule
                    banks={questionBank.banks}
                    chapters={questionBank.chapters}
                    questions={questionBank.questions}
                    records={records}
                    examHistory={examHistory}
                    soundEnabled={soundEnabled}
                    onCelebrate={triggerCelebrate}
                    onFinishExam={handleFinishExam}
                    onTelemetryAnswers={handleTelemetryExamAnswers}
                  />
                )}

                {activeTab === 'review' && (
                  <ReviewModule
                    banks={questionBank.banks}
                    chapters={questionBank.chapters}
                    questions={questionBank.questions}
                    notesMap={mergedNotes}
                    telemetryMap={telemetryMap}
                    questionVotes={tourActive ? undefined : questionVotes}
                    telemetryEnabled={telemetryEnabled}
                    records={records}
                    wrongBookMode={wrongBookMode}
                    onChangeWrongBookMode={handleChangeWrongBookMode}
                    soundEnabled={soundEnabled}
                    autoAdvance={autoAdvance}
                    onToggleAutoAdvance={handleToggleAutoAdvance}
                    onCelebrate={triggerCelebrate}
                    onRecordAnswer={handleRecordAnswer}
                    onTelemetryAnswer={handleTelemetryAnswer}
                    onVoteQuestion={tourActive ? undefined : handleVoteQuestion}
                    onToggleBookmark={handleToggleBookmark}
                    onRemoveFromWrongBook={handleRemoveFromWrongBook}
                    onReturnToWrongBook={handleReturnToWrongBook}
                  />
                )}

                {VAULT_ENABLED && activeTab === 'vault' && vaultData && (
                  <VaultModule
                    data={vaultData}
                    records={records}
                    telemetryMap={telemetryMap}
                    questionVotes={tourActive ? undefined : questionVotes}
                    telemetryEnabled={telemetryEnabled}
                    soundEnabled={soundEnabled}
                    autoAdvance={autoAdvance}
                    onToggleAutoAdvance={handleToggleAutoAdvance}
                    onCelebrate={triggerCelebrate}
                    onRecordAnswer={handleRecordAnswer}
                    onTelemetryAnswer={handleTelemetryAnswer}
                    onVoteQuestion={tourActive ? undefined : handleVoteQuestion}
                    onToggleBookmark={handleToggleBookmark}
                    onLock={handleLockVault}
                  />
                )}
              </div>
            )}

            <footer className="mx-auto mt-10 flex max-w-[1380px] flex-col items-center justify-center gap-1.5 border-t border-black/[0.06] px-4 pt-6 text-xs text-zinc-400 sm:flex-row sm:gap-3 sm:px-6 dark:border-white/[0.08] dark:text-zinc-500">
              <div className="flex items-center gap-2">
                <BuugooLogo size={15} />
                <span>布谷 · 习概备考通 · 离线优先本地存储</span>
              </div>
              <span
                aria-hidden="true"
                className="hidden text-zinc-300 sm:inline dark:text-zinc-700"
              >
                ·
              </span>
              <button
                type="button"
                onClick={handleOpenCommunityModal}
                className="inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-0.5 text-zinc-500 transition-colors duration-150 hover:bg-zinc-100 hover:text-zinc-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-400 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
              >
                <span>QQ 交流群：</span>
                <span className="bui-mono font-medium tabular-nums">{QQ_GROUP_NUMBER}</span>
              </button>
              <span
                aria-hidden="true"
                className="hidden text-zinc-300 sm:inline dark:text-zinc-700"
              >
                ·
              </span>
              <button
                type="button"
                onClick={handleOpenMigrationModal}
                className="inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-0.5 text-amber-700 transition-colors duration-150 hover:bg-amber-50 hover:text-amber-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 dark:text-amber-300 dark:hover:bg-amber-950/40 dark:hover:text-amber-200"
              >
                <ArrowRightLeft aria-hidden="true" className="size-3" />
                <span>升级新站 · 迁移进度 (sz.buugoo.com)</span>
              </button>
            </footer>
          </main>

          <LeftFocusDock
            zenMode={zenMode}
            fontScale={fontScale}
            isSprintActive={Boolean(searchDrill) || studySubMode === 'sprint'}
            onToggleZenMode={handleToggleZenMode}
            onCycleFontScale={handleCycleFontScale}
            onQuickSprint={handleGlobalQuickSprint}
          />

          <Drawer
            open={radarDrawerOpen}
            onClose={handleCloseRadarDrawer}
            side="right"
            panelDataTour="radar-panel"
            title="学习雷达"
            description="实时刷题状态与当前上下文助手"
          >
            <div className="p-4">
              <LearningRadarPanel
                variant="drawer"
                onAfterNavigate={handleCloseRadarDrawer}
                {...radarSharedProps}
              />
            </div>
          </Drawer>
        </div>

        <SearchModal
          open={searchModalOpen}
          questions={dedupedAllQuestions}
          onClose={handleCloseSearchModal}
          onStartDrill={handleStartSearchDrill}
        />

        <BackupModal
          open={backupModalOpen}
          initialSectionId={null}
          chapters={questionBank.chapters}
          notesMap={mergedNotes}
          customNotesMap={customNotes}
          records={records}
          examHistory={examHistory}
          examDate={examDate}
          telemetryEnabled={telemetryEnabled}
          onToggleTelemetry={handleToggleTelemetry}
          onClose={handleCloseBackupModal}
          onRestoreBackup={handleRestoreBackup}
          onSaveCustomSectionNote={handleSaveCustomSectionNote}
          onImportNotesJson={handleImportNotesJson}
          onResetCustomNotes={handleResetCustomNotes}
          onResetAllProgress={handleResetAllProgress}
          onOpenCloudSync={handleOpenCloudSync}
          onRestartOnboarding={handleRestartOnboarding}
          onNotify={notify}
        />

        <CloudSyncModal
          open={cloudSyncModalOpen}
          records={records}
          examHistory={examHistory}
          customNotesMap={customNotes}
          examDate={examDate}
          onClose={handleCloseCloudSync}
          onBackToSettings={handleBackFromCloudSync}
          onRestoreBackup={handleRestoreBackup}
          onNotify={notify}
        />

        <OnboardingTour
          open={tourActive}
          step={tourStep}
          soundEnabled={soundEnabled}
          onAdvance={handleTourAdvance}
          onSkip={handleSkipOnboarding}
          onComplete={handleCompleteOnboarding}
        />

        <TelemetrySetupModal
          open={setupModalOpen}
          onClose={() => setSetupModalOpen(false)}
          onCompleted={() => {
            notify('遥测服务已锁定激活');
            fetchTelemetryStatsPayload().then((res) => {
              if (res) setTelemetryMap(res.questions);
            });
          }}
        />

        {VAULT_ENABLED && (
          <VaultUnlockModal
            open={vaultModalOpen}
            onClose={() => setVaultModalOpen(false)}
            onSubmitPasscode={handleUnlockVault}
          />
        )}

        <CommunityModal
          open={communityModalOpen}
          onClose={handleCloseCommunityModal}
          onPersistSeen={handlePersistCommunitySeen}
          onNotify={notify}
        />

        <MigrationModal
          open={migrationModalOpen}
          records={records}
          examHistory={examHistory}
          customNotesMap={customNotes}
          examDate={examDate}
          onClose={handleCloseMigrationModal}
          onNotify={notify}
        />

        <ConfettiBurst trigger={confettiTrigger} />

        <AnimatePresence>
          {toast && (
            <motion.div
              role="status"
              aria-live="polite"
              initial={{ opacity: 0, y: 8, filter: 'blur(4px)' }}
              animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
              exit={{ opacity: 0, y: 8, filter: 'blur(4px)' }}
              transition={{ duration: 0.2, ease: EASE_OUT }}
              className="fixed right-4 bottom-[calc(4.75rem+env(safe-area-inset-bottom))] z-50 sm:right-5 sm:bottom-5"
            >
              <StatusPill tone="inverted" dot className="px-3.5 py-2 shadow-lg">
                {toast}
              </StatusPill>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </MotionConfig>
  );
}
