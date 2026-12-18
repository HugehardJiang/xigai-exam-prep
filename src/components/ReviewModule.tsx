import {
  BarChart3,
  Bookmark,
  Brain,
  CheckCircle2,
  Flame,
  Play,
  RotateCcw,
  Shuffle,
  Trash2,
} from 'lucide-react';
import React, { useEffect, useMemo, useState } from 'react';
import { FOCUS_RING, enterStyle } from '../lib/motion';
import { cn } from '../lib/utils';
import type {
  BankMeta,
  ChapterMeta,
  Question,
  QuestionRecord,
  QuestionTelemetryStat,
  QuestionVote,
  SectionNote,
  TelemetryAnswerMeta,
} from '../types';
import { shuffleArray } from '../utils/examGenerator';
import { computeWeakSections } from '../utils/questionUtils';
import { isDueForEbbinghaus } from '../utils/storage';
import type { GradedState } from './practice/PracticeFeedback';
import { PracticeView } from './PracticeView';
import { Badge, Button, Card, EmptyState, HoldButton, SmoothTabs } from './bui';

interface ReviewModuleProps {
  banks: BankMeta[];
  chapters: ChapterMeta[];
  questions: Question[];
  notesMap: Record<string, SectionNote>;
  telemetryMap?: Record<string, QuestionTelemetryStat>;
  questionVotes?: Record<string, QuestionVote>;
  telemetryEnabled?: boolean;
  records: Record<string, QuestionRecord>;
  soundEnabled: boolean;
  autoAdvance: boolean;
  onToggleAutoAdvance: () => void;
  onCelebrate: () => void;
  onRecordAnswer: (
    questionId: string,
    isCorrect: boolean,
    durationSec: number,
    comboAfterAnswer?: number,
  ) => { removedFromWrongBook: boolean; record: QuestionRecord };
  onTelemetryAnswer?: (meta: TelemetryAnswerMeta) => void;
  onVoteQuestion?: (questionId: string, vote: QuestionVote | 'none', graded: GradedState) => void;
  onToggleBookmark: (questionId: string) => void;
  onRemoveFromWrongBook: (questionId: string) => void;
  onDrillActiveChange?: (active: boolean) => void;
}

type ReviewSubTab = 'wrong' | 'special' | 'bookmarks';
type MultiScope = 'all' | '5opts' | string;

export const ReviewModule: React.FC<ReviewModuleProps> = React.memo(
  ({
    banks,
    chapters,
    questions,
    notesMap,
    telemetryMap,
    questionVotes,
    telemetryEnabled = true,
    records,
    soundEnabled,
    autoAdvance,
    onToggleAutoAdvance,
    onCelebrate,
    onRecordAnswer,
    onTelemetryAnswer,
    onVoteQuestion,
    onToggleBookmark,
    onRemoveFromWrongBook,
    onDrillActiveChange,
  }) => {
    const [subTab, setSubTab] = useState<ReviewSubTab>('wrong');
    const [chapterFilter, setChapterFilter] = useState<string>('all');
    const [multiScope, setMultiScope] = useState<MultiScope>('all');

    const [drillSession, setDrillSession] = useState<{
      title: string;
      wrongBookMode: boolean;
      source: 'practice' | 'wrong_book' | 'ebbinghaus' | 'multi_drill' | 'judge_drill' | 'bookmark';
      questions: Question[];
    } | null>(null);

    useEffect(() => {
      onDrillActiveChange?.(Boolean(drillSession));
      return () => onDrillActiveChange?.(false);
    }, [drillSession, onDrillActiveChange]);

    const wrongQuestions = useMemo(() => {
      return questions
        .filter((q) => {
          if (!records[q.id]?.inWrongBook) return false;
          if (chapterFilter !== 'all' && q.chapterId !== chapterFilter) return false;
          return true;
        })
        .sort((a, b) => (records[b.id]?.wrongCount ?? 0) - (records[a.id]?.wrongCount ?? 0));
    }, [questions, records, chapterFilter]);

    const redListQuestions = useMemo(
      () =>
        questions
          .filter((q) => (records[q.id]?.wrongCount ?? 0) >= 2 && records[q.id]?.inWrongBook)
          .sort((a, b) => (records[b.id]?.wrongCount ?? 0) - (records[a.id]?.wrongCount ?? 0)),
      [questions, records],
    );

    const weakSections = useMemo(
      () => computeWeakSections(chapters, questions, records).slice(0, 3),
      [chapters, questions, records],
    );

    const [nowTs, setNowTs] = useState(() => Date.now());
    useEffect(() => {
      const id = window.setInterval(() => setNowTs(Date.now()), 30000);
      return () => window.clearInterval(id);
    }, []);

    const dueEbbinghaus = useMemo(() => {
      return questions.filter((q) => isDueForEbbinghaus(records[q.id], nowTs));
    }, [questions, records, nowTs]);

    const allMultipleQuestions = useMemo(
      () => questions.filter((q) => q.type === 'multiple'),
      [questions],
    );

    const fiveOptMultipleCount = useMemo(
      () => allMultipleQuestions.filter((q) => q.options.length === 5).length,
      [allMultipleQuestions],
    );

    const multiScopeItems = useMemo(() => {
      const items: { id: MultiScope; title: string }[] = [
        { id: 'all', title: `全部题库 (${allMultipleQuestions.length}题)` },
      ];
      for (const b of banks) {
        const cnt = allMultipleQuestions.filter((q) => q.bankId === b.id).length;
        if (cnt > 0) {
          const shortName = b.name.split('·')[0] || b.name;
          items.push({ id: b.id, title: `${shortName} (${cnt}题)` });
        }
      }
      if (fiveOptMultipleCount > 0) {
        items.push({ id: '5opts', title: `仅五选项 (${fiveOptMultipleCount}题)` });
      }
      return items;
    }, [banks, allMultipleQuestions, fiveOptMultipleCount]);

    const effectiveMultiScope = useMemo<MultiScope>(
      () => (multiScopeItems.some((it) => it.id === multiScope) ? multiScope : 'all'),
      [multiScopeItems, multiScope],
    );

    const multiPool = useMemo(() => {
      return allMultipleQuestions.filter((q) => {
        if (effectiveMultiScope === 'all') return true;
        if (effectiveMultiScope === '5opts') return q.options.length === 5;
        return q.bankId === effectiveMultiScope;
      });
    }, [allMultipleQuestions, effectiveMultiScope]);

    const judgePool = useMemo(() => questions.filter((q) => q.type === 'judge'), [questions]);

    const hardestTelemetryPool = useMemo(() => {
      if (!telemetryMap) return [];
      return questions
        .filter((q) => Boolean(telemetryMap[q.id]))
        .sort((a, b) => {
          const sa = telemetryMap[a.id]!;
          const sb = telemetryMap[b.id]!;
          if (sa.accuracy !== sb.accuracy) return sa.accuracy - sb.accuracy;
          return sb.n - sa.n;
        })
        .slice(0, 50);
    }, [questions, telemetryMap]);

    const bookmarkedQuestions = useMemo(
      () => questions.filter((q) => records[q.id]?.bookmarked),
      [questions, records],
    );

    const handleClearWrongBook = () => {
      for (const q of wrongQuestions) {
        onRemoveFromWrongBook(q.id);
      }
    };

    if (drillSession) {
      return (
        <div className="mx-auto max-w-3xl px-4 py-6 sm:px-6">
          <PracticeView
            title={drillSession.title}
            questions={drillSession.questions}
            records={records}
            notesMap={notesMap}
            telemetryMap={telemetryMap}
            questionVotes={questionVotes}
            telemetryEnabled={telemetryEnabled}
            source={drillSession.source}
            wrongBookMode={drillSession.wrongBookMode}
            soundEnabled={soundEnabled}
            autoAdvance={autoAdvance}
            onToggleAutoAdvance={onToggleAutoAdvance}
            onCelebrate={onCelebrate}
            onRecordAnswer={onRecordAnswer}
            onTelemetryAnswer={onTelemetryAnswer}
            onVoteQuestion={onVoteQuestion}
            onToggleBookmark={onToggleBookmark}
            onExit={() => {
              setDrillSession(null);
              setNowTs(Date.now());
            }}
          />
        </div>
      );
    }

    const subTabs = [
      {
        id: 'wrong',
        title: '错题本',
        icon: RotateCcw,
        badge: wrongQuestions.length || undefined,
        badgeTone: dueEbbinghaus.length > 0 ? ('danger' as const) : ('default' as const),
      },
      { id: 'special', title: '专项突击', icon: Flame },
      {
        id: 'bookmarks',
        title: '收藏夹',
        icon: Bookmark,
        badge: bookmarkedQuestions.length || undefined,
      },
    ];

    return (
      <div className="mx-auto max-w-5xl space-y-5 px-2.5 py-4 sm:px-6 sm:py-5">
        <div className="space-y-5">
          <div className="min-w-0 space-y-5">
            {/* Sub-navigation SmoothTabs */}
            <div
              className="bui-enter flex items-center justify-between gap-3"
              style={enterStyle(0)}
            >
              <SmoothTabs
                items={subTabs}
                value={subTab}
                onChange={(id) => setSubTab(id as ReviewSubTab)}
                label="复习模块切换"
                className="w-full sm:w-auto"
                tablistClassName="w-full justify-between sm:w-auto"
                tabClassName="flex-1 justify-center px-2 py-1.5 text-xs sm:flex-none sm:px-3"
              />
            </div>

            {subTab === 'wrong' && (
              <div className="space-y-4">
                {/* Weakness Diagnosis & Red-List Card */}
                {(weakSections.length > 0 || redListQuestions.length > 0) && (
                  <Card radius="2xl" className="bui-enter p-3.5 sm:p-5" style={enterStyle(1)}>
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
                          薄弱诊断与考前红榜
                        </h3>
                        <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                          基于答题正确率识别最需巩固的小节，点击卡片直接开始突击。
                        </p>
                      </div>

                      {redListQuestions.length > 0 && (
                        <Button
                          variant="destructive"
                          size="sm"
                          onClick={() =>
                            setDrillSession({
                              title: '考前红榜突击（错 ≥ 2 次顽固题）',
                              wrongBookMode: true,
                              source: 'wrong_book',
                              questions: [...redListQuestions],
                            })
                          }
                          className="rounded-full"
                        >
                          <Flame aria-hidden="true" className="size-3.5 fill-current" />
                          <span>考前红榜突击</span>
                          <span className="rounded-full bg-white/20 px-1.5 py-0.2 text-[10px] font-semibold tabular-nums">
                            {redListQuestions.length}
                          </span>
                        </Button>
                      )}
                    </div>

                    {weakSections.length > 0 && (
                      <div className="mt-4 grid gap-2.5 sm:grid-cols-3">
                        {weakSections.map((ws) => (
                          <button
                            key={ws.sectionId}
                            type="button"
                            onClick={() => {
                              const pool = questions.filter(
                                (q) =>
                                  q.sectionId === ws.sectionId &&
                                  (records[q.id]?.inWrongBook ||
                                    records[q.id]?.lastResult !== 'correct'),
                              );
                              setDrillSession({
                                title: `薄弱小节突击 · ${ws.sectionTitle}`,
                                wrongBookMode: true,
                                source: 'wrong_book',
                                questions:
                                  pool.length > 0
                                    ? pool
                                    : questions.filter((q) => q.sectionId === ws.sectionId),
                              });
                            }}
                            className={cn(
                              'flex flex-col justify-between rounded-xl border border-zinc-200 bg-zinc-50/70 p-3 text-left transition-colors duration-150 ease-out hover:border-zinc-300 hover:bg-zinc-100/80 dark:border-zinc-800 dark:bg-zinc-900/50 dark:hover:border-zinc-700 dark:hover:bg-zinc-900',
                              FOCUS_RING,
                            )}
                          >
                            <div className="flex items-start justify-between gap-2">
                              <span className="text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                                {ws.chapterTitle}
                              </span>
                              <Badge variant={ws.accuracy < 60 ? 'danger' : 'warning'} size="sm">
                                {ws.accuracy}%
                              </Badge>
                            </div>
                            <div className="mt-1.5 truncate text-xs font-semibold text-zinc-950 dark:text-zinc-50">
                              {ws.sectionTitle.replace(/^第[一二三]节\s+/, '')}
                            </div>
                            <div className="mt-1 text-[11px] text-zinc-500 tabular-nums dark:text-zinc-400">
                              已练 {ws.attempted} 题 · 错题 {ws.wrongCount}
                            </div>
                          </button>
                        ))}
                      </div>
                    )}
                  </Card>
                )}

                {/* Filter & Action Toolbar Card */}
                <Card
                  radius="2xl"
                  className="bui-enter flex flex-wrap items-center justify-between gap-3 p-4"
                  style={enterStyle(2)}
                >
                  <select
                    aria-label="按章节筛选错题"
                    value={chapterFilter}
                    onChange={(e) => setChapterFilter(e.target.value)}
                    className={cn(
                      'h-8 rounded-lg border border-zinc-200 bg-white px-3 text-xs font-medium text-zinc-900 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100',
                      FOCUS_RING,
                    )}
                  >
                    <option value="all">全部章节</option>
                    {chapters.map((ch) => (
                      <option key={ch.id} value={ch.id}>
                        {ch.title} {ch.index > 0 ? ch.subtitle : ''}
                      </option>
                    ))}
                  </select>

                  <div className="flex flex-wrap items-center gap-2">
                    {dueEbbinghaus.length > 0 && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() =>
                          setDrillSession({
                            title: '艾宾浩斯到期复习',
                            wrongBookMode: true,
                            source: 'ebbinghaus',
                            questions: shuffleArray(dueEbbinghaus),
                          })
                        }
                      >
                        <Brain aria-hidden="true" className="size-3.5" />
                        <span>艾宾浩斯到期复习</span>
                        <Badge variant="danger" size="sm">
                          {dueEbbinghaus.length}
                        </Badge>
                      </Button>
                    )}

                    <Button
                      size="sm"
                      disabled={wrongQuestions.length === 0}
                      onClick={() =>
                        setDrillSession({
                          title: '错题重刷（连对 2 次自动移出）',
                          wrongBookMode: true,
                          source: 'wrong_book',
                          questions: [...wrongQuestions],
                        })
                      }
                    >
                      <Play aria-hidden="true" className="size-3.5 fill-current" />
                      <span>重刷全部错题 ({wrongQuestions.length})</span>
                    </Button>

                    <HoldButton
                      variant="danger"
                      holdDuration={1000}
                      holdingLabel="继续按住清空…"
                      completeLabel="已清空"
                      disabled={wrongQuestions.length === 0}
                      onHoldComplete={handleClearWrongBook}
                      className="h-8 min-w-32 px-3 text-xs"
                    >
                      长按清空错题
                    </HoldButton>
                  </div>
                </Card>

                {/* Wrong Questions List or EmptyState */}
                {wrongQuestions.length === 0 ? (
                  <EmptyState
                    icon={CheckCircle2}
                    title="云淡风轻，暂无错题"
                    description="做错的题目会自动收入此处，连续答对两次即可自动移出。"
                  />
                ) : (
                  <div className="space-y-2.5">
                    {wrongQuestions.map((q) => {
                      const rec = records[q.id]!;
                      const isRedList = rec.wrongCount >= 2;
                      return (
                        <Card
                          key={q.id}
                          radius="xl"
                          className="bui-cv-auto flex items-start justify-between gap-3 p-4"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="mb-1.5 flex flex-wrap items-center gap-1.5 text-xs">
                              <Badge variant="subtle" size="sm">
                                {q.type === 'judge'
                                  ? '判断'
                                  : q.type === 'single'
                                    ? '单选'
                                    : '多选'}
                              </Badge>
                              <Badge variant="outline" size="sm">
                                {q.bankName}
                              </Badge>
                              <Badge variant={isRedList ? 'danger' : 'warning'} size="sm">
                                {isRedList && (
                                  <Flame aria-hidden="true" className="size-2.5 fill-current" />
                                )}
                                <span>
                                  {isRedList ? '红榜 · ' : ''}错 {rec.wrongCount} 次
                                </span>
                              </Badge>
                              <Badge variant="success" size="sm">
                                连对 {rec.consecutiveCorrect}/2 移出
                              </Badge>
                            </div>

                            <p className="text-sm leading-relaxed font-medium text-zinc-950 dark:text-zinc-50">
                              {q.stem}
                            </p>
                            <p className="mt-1.5 text-xs font-medium text-emerald-600 tabular-nums dark:text-emerald-400">
                              参考答案：{q.answerStr}
                            </p>
                            {q.explanation && (
                              <p className="mt-1 text-xs leading-relaxed text-zinc-600 dark:text-zinc-400">
                                <span className="font-medium text-zinc-800 dark:text-zinc-200">
                                  解析：
                                </span>
                                {q.explanation}
                              </p>
                            )}
                          </div>

                          <div className="flex shrink-0 items-center gap-1.5">
                            <Button
                              variant="outline"
                              size="xs"
                              onClick={() =>
                                setDrillSession({
                                  title: '错题重刷',
                                  wrongBookMode: true,
                                  source: 'wrong_book',
                                  questions: [q],
                                })
                              }
                            >
                              重刷
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              onClick={() => onRemoveFromWrongBook(q.id)}
                              aria-label="移出错题本"
                              title="移出错题本"
                              className="size-7 text-zinc-400 hover:text-rose-600 dark:text-zinc-500 dark:hover:text-rose-400"
                            >
                              <Trash2 aria-hidden="true" className="size-3.5" />
                            </Button>
                          </div>
                        </Card>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {subTab === 'special' && (
              <div className="grid gap-5 md:grid-cols-2">
                <Card
                  radius="2xl"
                  className="bui-enter flex flex-col justify-between p-6"
                  style={enterStyle(1)}
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="text-base font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
                        多选题专项突击
                      </h3>
                      <Badge variant="subtle" size="sm">
                        {multiPool.length} 题
                      </Badge>
                    </div>
                    <p className="mt-1.5 text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
                      专攻机考最易失分的漏选/错选题目，支持 A-D 四选项与 A-E 五选项。
                    </p>

                    <div className="mt-4">
                      <SmoothTabs
                        items={multiScopeItems}
                        value={effectiveMultiScope}
                        onChange={(id) => setMultiScope(id as MultiScope)}
                        label="多选题范围"
                        tablistClassName="flex-wrap gap-0.5"
                        tabClassName="px-2.5 py-1.5 text-xs sm:px-3.5 sm:text-[13px]"
                      />
                    </div>
                  </div>

                  <div className="mt-6 flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      disabled={multiPool.length === 0}
                      onClick={() =>
                        setDrillSession({
                          title: '多选题专项训练',
                          wrongBookMode: false,
                          source: 'multi_drill',
                          questions: [...multiPool],
                        })
                      }
                    >
                      <Play aria-hidden="true" className="size-3.5 fill-current" />
                      <span>顺序开刷 ({multiPool.length})</span>
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={multiPool.length === 0}
                      onClick={() =>
                        setDrillSession({
                          title: '多选题随机突击',
                          wrongBookMode: false,
                          source: 'multi_drill',
                          questions: shuffleArray(multiPool),
                        })
                      }
                    >
                      <Shuffle aria-hidden="true" className="size-3.5" />
                      <span>随机开刷</span>
                    </Button>
                  </div>
                </Card>

                <Card
                  radius="2xl"
                  className="bui-enter flex flex-col justify-between p-6"
                  style={enterStyle(2)}
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="text-base font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
                        概念辨析判断题
                      </h3>
                      <Badge variant="subtle" size="sm">
                        {judgePool.length} 题
                      </Badge>
                    </div>
                    <p className="mt-1.5 text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
                      精选概念辨析判断题，快速排除易混概念干扰（快捷键 1 对 / 2 错）。
                    </p>
                  </div>

                  <div className="mt-6 flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      disabled={judgePool.length === 0}
                      onClick={() =>
                        setDrillSession({
                          title: '判断题专项训练',
                          wrongBookMode: false,
                          source: 'judge_drill',
                          questions: [...judgePool],
                        })
                      }
                    >
                      <Play aria-hidden="true" className="size-3.5 fill-current" />
                      <span>顺序开刷 ({judgePool.length})</span>
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={judgePool.length === 0}
                      onClick={() =>
                        setDrillSession({
                          title: '判断题随机快刷',
                          wrongBookMode: false,
                          source: 'judge_drill',
                          questions: shuffleArray(judgePool),
                        })
                      }
                    >
                      <Shuffle aria-hidden="true" className="size-3.5" />
                      <span>随机开刷</span>
                    </Button>
                  </div>
                </Card>

                {hardestTelemetryPool.length >= 5 && (
                  <Card
                    radius="2xl"
                    className="bui-enter flex flex-col justify-between p-6 md:col-span-2"
                    style={enterStyle(3)}
                  >
                    <div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <BarChart3
                            aria-hidden="true"
                            className="size-4 text-rose-600 dark:text-rose-400"
                          />
                          <h3 className="text-base font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
                            全站高频易错榜
                          </h3>
                        </div>
                        <Badge variant="danger" size="sm">
                          Top {hardestTelemetryPool.length} 题
                        </Badge>
                      </div>
                      <p className="mt-1.5 text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
                        基于真实首答数据并经贝叶斯平滑与作答效度过滤，筛选全站正确率最低的高危易错题（按低正确率排序）。
                      </p>
                    </div>

                    <div className="mt-5 flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        onClick={() =>
                          setDrillSession({
                            title: '全站高频易错榜专练',
                            wrongBookMode: false,
                            source: 'practice',
                            questions: [...hardestTelemetryPool],
                          })
                        }
                      >
                        <Play aria-hidden="true" className="size-3.5 fill-current" />
                        <span>按最易错开刷 ({hardestTelemetryPool.length})</span>
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() =>
                          setDrillSession({
                            title: '全站易错榜随机突击',
                            wrongBookMode: false,
                            source: 'practice',
                            questions: shuffleArray(hardestTelemetryPool),
                          })
                        }
                      >
                        <Shuffle aria-hidden="true" className="size-3.5" />
                        <span>随机开刷</span>
                      </Button>
                    </div>
                  </Card>
                )}
              </div>
            )}

            {subTab === 'bookmarks' && (
              <div className="space-y-3">
                <Card
                  radius="2xl"
                  className="bui-enter flex items-center justify-between gap-3 p-4"
                  style={enterStyle(1)}
                >
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
                      收藏题目
                    </span>
                    <Badge variant="subtle" size="sm">
                      {bookmarkedQuestions.length}
                    </Badge>
                  </div>

                  <Button
                    size="sm"
                    disabled={bookmarkedQuestions.length === 0}
                    onClick={() =>
                      setDrillSession({
                        title: '收藏夹练习',
                        wrongBookMode: false,
                        source: 'bookmark',
                        questions: [...bookmarkedQuestions],
                      })
                    }
                  >
                    <Play aria-hidden="true" className="size-3.5 fill-current" />
                    <span>刷收藏题</span>
                  </Button>
                </Card>

                {bookmarkedQuestions.length === 0 ? (
                  <EmptyState
                    icon={Bookmark}
                    title="尚未收藏题目"
                    description="刷题时点击右上角书签或按 S 键即可收录到此处。"
                  />
                ) : (
                  <div className="space-y-2.5">
                    {bookmarkedQuestions.map((q) => (
                      <Card
                        key={q.id}
                        radius="xl"
                        className="bui-cv-auto flex items-start justify-between gap-3 p-4"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
                            <Badge variant="subtle" size="sm">
                              {q.type === 'judge' ? '判断' : q.type === 'single' ? '单选' : '多选'}
                            </Badge>
                            <Badge variant="outline" size="sm">
                              {q.bankName}
                            </Badge>
                          </div>
                          <p className="text-sm leading-relaxed font-medium text-zinc-950 dark:text-zinc-50">
                            {q.stem}
                          </p>
                          <p className="mt-1.5 text-xs font-medium text-emerald-600 tabular-nums dark:text-emerald-400">
                            参考答案：{q.answerStr}
                          </p>
                          {q.explanation && (
                            <p className="mt-1 text-xs leading-relaxed text-zinc-600 dark:text-zinc-400">
                              <span className="font-medium text-zinc-800 dark:text-zinc-200">
                                解析：
                              </span>
                              {q.explanation}
                            </p>
                          )}
                        </div>
                        <Button
                          variant="ghost"
                          size="xs"
                          onClick={() => onToggleBookmark(q.id)}
                          className="shrink-0 text-zinc-500 hover:text-rose-600 dark:text-zinc-400 dark:hover:text-rose-400"
                        >
                          取消收藏
                        </Button>
                      </Card>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    );
  },
);
