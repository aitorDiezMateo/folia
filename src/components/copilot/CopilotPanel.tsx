import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ArrowUp,
  BarChart3,
  Check,
  ChevronDown,
  Copy,
  Cpu,
  FlaskConical,
  GitBranch,
  GitCompare,
  Pin,
  ScanSearch,
  Sigma,
  SlidersHorizontal,
  Sparkles,
  Square,
  Table2,
  Workflow,
  X,
} from 'lucide-react';
import { api, shareInflight } from '../../services/api';
import { hasProvider, isLocalOutput, isMetadataOnly, modelLabel } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type {
  ChatMessage,
  ChatScope,
  ChatStreamMeta,
  CitationChip,
  LanguageCode,
  LivingBlock,
  Paper,
  PaperSection,
  TokenBudgetMode,
} from '../../types/folia';
import { MarkdownRenderer } from '../common/MarkdownRenderer';
import { Button, ConfirmDelete, IconButton, MenuItem, PageChip, Popover, SkeletonLines } from '../common/ui';
import { InsightTool, type ToolRequest } from './InsightTool';

interface CopilotPanelProps {
  paper: Paper;
  sections: PaperSection[];
  blocks: LivingBlock[];
  lang: LanguageCode;
  onBlocksChanged: () => Promise<void>;
  onJumpToPage: (page: number) => void;
}

interface LiveAnswer {
  content: string;
  meta: ChatStreamMeta | null;
}

interface Command {
  name: string;
  label: string;
  icon: React.ReactNode;
  run: () => void;
}

const ICON = 'size-3.5';

/** Why a stream was aborted; decides whether the partial answer is worth keeping. */
type AbortReason = 'stop' | 'leave' | 'clear';

function uniqueCitations(list: CitationChip[] | undefined): CitationChip[] {
  const map = new Map<string, CitationChip>();
  (list || []).forEach((c) => {
    const key = `${c.paper_id}|${c.page_number}|${c.section_title}`;
    if (!map.has(key)) map.set(key, c);
  });
  return [...map.values()];
}

/** A question asked about a selection travels as `> quote` followed by the question. */
function splitQuote(content: string): { quote: string; question: string } {
  const match = content.match(/^((?:> ?.*\n)+)\n([\s\S]*)$/);
  if (!match) return { quote: '', question: content };
  return { quote: match[1].replace(/^> ?/gm, '').trim(), question: match[2] };
}

export const CopilotPanel: React.FC<CopilotPanelProps> = ({
  paper,
  sections,
  blocks,
  lang,
  onBlocksChanged,
  onJumpToPage,
}) => {
  const { t } = useTranslation();
  const {
    groups,
    settings,
    activeSectionKey,
    visualCrop,
    setVisualCrop,
    pendingCopilotPrompt,
    consumePendingCopilot,
    showCopilot,
    openStudio,
    launchStudioLab,
    openPaperTab,
    setSettingsOpen,
    notify,
  } = useFoliaStore();

  const [messages, setMessages] = useState<ChatMessage[] | null>(null);
  const [live, setLive] = useState<LiveAnswer | null>(null);
  const [failure, setFailure] = useState<{ message: string; question: string; stopped?: boolean } | null>(null);
  const [lastMeta, setLastMeta] = useState<ChatStreamMeta | null>(null);
  const [scope, setScope] = useState<ChatScope>('full_paper');
  const [groupId, setGroupId] = useState('');
  const [input, setInput] = useState('');
  const [quote, setQuote] = useState('');
  const [tool, setTool] = useState<ToolRequest | null>(null);
  const [questions, setQuestions] = useState<string[] | null>(null);
  const [wantsQuestions, setWantsQuestions] = useState(false);
  const [copiedId, setCopiedId] = useState('');
  const [commandCursor, setCommandCursor] = useState(0);

  const abortRef = useRef<AbortController | null>(null);
  const lastTopRef = useRef(0);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const followRef = useRef(true);

  const stub = isMetadataOnly(paper);
  const tokenBudgetMode = (settings.token_budget_mode as TokenBudgetMode) || 'balanced';
  /** Eco leaves suggestions unwritten until the reader asks for them or starts composing. */
  const holdQuestions = tokenBudgetMode === 'eco' && !wantsQuestions;
  const projectGroups = groups.filter((g) => g.project_id === paper.project_id);
  const activeSection = sections.find((s) => s.section_key === activeSectionKey);
  const empty = messages !== null && messages.length === 0 && !live && !failure;

  /* ----- Loading ----- */

  useEffect(() => {
    let current = true;
    api
      .listChat(paper.id)
      .then((list) => current && setMessages(list))
      .catch(() => current && setMessages([]));
    return () => {
      current = false;
      abortRef.current?.abort('leave' satisfies AbortReason);
    };
  }, [paper.id]);

  useEffect(() => {
    if (!empty || stub || holdQuestions || questions !== null) return;
    let current = true;
    shareInflight(`questions|${paper.id}`, () => api.getSuggestedQuestions(paper.id))
      .then((res) => current && setQuestions((res.questions || []).slice(0, 4)))
      .catch(() => current && setQuestions([]));
    return () => {
      current = false;
    };
  }, [empty, stub, holdQuestions, questions, paper.id]);

  useEffect(() => {
    setScope((s) => (visualCrop ? 'visual_crop' : s === 'visual_crop' ? 'full_paper' : s));
    if (visualCrop) inputRef.current?.focus();
  }, [visualCrop]);

  useEffect(() => {
    if (!pendingCopilotPrompt) return;
    const { text, action } = pendingCopilotPrompt;
    consumePendingCopilot();
    if (action === 'ask') {
      setTool(null);
      setQuote(text.slice(0, 1200));
      requestAnimationFrame(() => inputRef.current?.focus());
    } else setTool({ kind: action, input: text });
  }, [pendingCopilotPrompt, consumePendingCopilot]);

  const wasShown = useRef(showCopilot);
  useEffect(() => {
    if (showCopilot && !wasShown.current) inputRef.current?.focus();
    wasShown.current = showCopilot;
  }, [showCopilot]);

  // Follow the answer while the reader is at the bottom; stop as soon as they scroll up.
  useEffect(() => {
    const log = logRef.current;
    if (log && followRef.current) log.scrollTop = log.scrollHeight;
  }, [messages, live, failure]);

  // Fonts and formulas settle after the text is in place, so growth is followed too.
  const keepFollowing = useCallback((content: HTMLDivElement) => {
    const observer = new ResizeObserver(() => {
      if (logRef.current && followRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, []);

  /* ----- Conversation ----- */

  const send = async (question: string) => {
    if (!question.trim() || live) return;
    setFailure(null);
    setTool(null);
    followRef.current = true;

    const controller = new AbortController();
    abortRef.current = controller;
    const localId = `local-${crypto.randomUUID()}`;
    const base = {
      paper_id: paper.id,
      project_id: paper.project_id,
      scope,
      scope_ref: scope === 'current_section' ? activeSectionKey : scope === 'topic_group' ? groupId : '',
    };
    const localMessage = (role: 'user' | 'assistant', id: string, content: string): ChatMessage => ({
      ...base,
      id,
      role,
      content,
      citations: [],
      visual: null,
      created_at: '',
    });
    setMessages((prev) => [...(prev || []), localMessage('user', localId, question)]);

    let content = '';
    let meta: ChatStreamMeta | null = null;
    let frame = 0;
    const paint = () => {
      frame = 0;
      setLive({ content, meta });
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(paint);
    };
    setLive({ content: '', meta: null });

    try {
      await api.streamChat(
        {
          ...base,
          question,
          crop_image_base64: scope === 'visual_crop' ? visualCrop?.imageBase64 : null,
          crop_text: scope === 'visual_crop' ? visualCrop?.text : null,
          language: lang,
        },
        {
          onUser: (msg) => setMessages((prev) => (prev || []).map((m) => (m.id === localId ? msg : m))),
          onMeta: (m) => {
            meta = m;
            setLastMeta(m);
            schedule();
          },
          onDelta: (delta) => {
            content += delta;
            schedule();
          },
          onDone: (msg) =>
            setMessages((prev) => [
              ...(prev || []),
              { ...msg, citations: msg.citations?.length ? msg.citations : meta?.citations || [] },
            ]),
        },
        controller.signal
      );
    } catch (err: any) {
      const aborted = controller.signal.aborted ? (controller.signal.reason as AbortReason) : null;
      if (aborted === 'clear') return;
      const citations = (meta as ChatStreamMeta | null)?.citations || [];
      if (content.trim()) {
        const id = `${localId}-partial`;
        const partial = { ...localMessage('assistant', id, content), citations, stopped: Boolean(aborted) };
        setMessages((prev) => [...(prev || []), partial]);
        if (aborted) {
          api
            .savePartialChat(paper.id, { content, citations, scope: base.scope, scope_ref: base.scope_ref })
            .catch(() => {}); // Best effort: older sidecars do not have this endpoint.
        }
      }
      if (!aborted) setFailure({ message: err?.message || t('app.requestFailed'), question });
      else if (!content.trim()) setFailure({ message: t('copilot.stoppedEarly'), question, stopped: true });
    } finally {
      cancelAnimationFrame(frame);
      setLive(null);
      abortRef.current = null;
    }
  };

  const submit = () => {
    const text = input.trim();
    if (live || (!text && !quote)) return;
    const question = quote
      ? `${quote
          .split('\n')
          .map((l) => `> ${l}`)
          .join('\n')}\n\n${text || t('copilot.explainPassage')}`
      : text;
    setInput('');
    setQuote('');
    void send(question);
  };

  const retry = () => {
    if (!failure) return;
    const { question } = failure;
    // The unanswered question is about to be asked again; do not show it twice.
    setMessages((prev) => {
      const list = [...(prev || [])];
      while (list.length && !(list[list.length - 1].role === 'user' && list[list.length - 1].content === question)) list.pop();
      return list.slice(0, -1);
    });
    void send(question);
  };

  const clear = async () => {
    abortRef.current?.abort('clear' satisfies AbortReason);
    try {
      await api.clearChat(paper.id);
      setMessages([]);
      setFailure(null);
    } catch {
      notify(t('app.requestFailed'), 'error');
    }
  };

  const pinnedAnswers = useMemo(
    () => new Set(blocks.filter((b) => b.block_type === 'pinned_qa').map((b) => b.content.answer)),
    [blocks]
  );

  const pin = async (msg: ChatMessage, index: number) => {
    const asked = (messages || []).slice(0, index).reverse().find((m) => m.role === 'user');
    try {
      await api.pinQAToPaper(paper.id, {
        question: splitQuote(asked?.content || '').question,
        answer: msg.content,
        section_id: activeSectionKey,
        citations: msg.citations,
        language: lang,
      });
      await onBlocksChanged();
    } catch {
      notify(t('app.requestFailed'), 'error');
    }
  };

  const copy = async (msg: ChatMessage) => {
    try {
      await navigator.clipboard.writeText(msg.content);
      setCopiedId(msg.id);
      setTimeout(() => setCopiedId(''), 1500);
    } catch {
      notify(t('app.copyFailed'), 'error');
    }
  };

  const openCitation = useCallback(
    (c: Pick<CitationChip, 'paper_id' | 'page_number'>) => {
      if (c.paper_id && c.paper_id !== paper.id) openPaperTab(c.paper_id, c.page_number);
      else onJumpToPage(c.page_number);
    },
    [paper.id, openPaperTab, onJumpToPage]
  );

  /** Inline `[Page 4]` only carries a page; the source list says which paper it belongs to. */
  const openInlinePage = (citations: CitationChip[]) => (page: number) => {
    const match = citations.filter((c) => c.page_number === page);
    openCitation(match.find((c) => c.paper_id === paper.id) || match[0] || { paper_id: paper.id, page_number: page });
  };

  /* ----- Commands ----- */

  const commands: Command[] = [
    { name: 'diagram', label: t('studio.architecture'), icon: <Workflow className={ICON} />, run: () => openStudio('architecture') },
    { name: 'critique', label: t('studio.reviewer2'), icon: <ScanSearch className={ICON} />, run: () => openStudio('reviewer2') },
    { name: 'equations', label: t('reader.breakdownEq'), icon: <Sigma className={ICON} />, run: () => setTool({ kind: 'equation', input: '' }) },
    { name: 'table', label: t('reader.translateTable'), icon: <Table2 className={ICON} />, run: () => setTool({ kind: 'table', input: '' }) },
    { name: 'trace', label: t('studio.algorithm'), icon: <Cpu className={ICON} />, run: () => openStudio('algorithm') },
    { name: 'graph', label: t('studio.prereq'), icon: <GitBranch className={ICON} />, run: () => openStudio('prereq') },
    { name: 'chart', label: t('studio.table_chart'), icon: <BarChart3 className={ICON} />, run: () => openStudio('table_chart') },
    { name: 'sim', label: t('studio.micro_sim'), icon: <SlidersHorizontal className={ICON} />, run: () => openStudio('micro_sim') },
    {
      name: 'compare',
      label: t('copilot.compare'),
      icon: <GitCompare className={ICON} />,
      run: () => {
        setScope('topic_group');
        setGroupId(paper.group_ids[0] || '');
        setInput(t('copilot.comparePrompt'));
        requestAnimationFrame(() => inputRef.current?.focus());
      },
    },
  ];
  const slash = input.match(/^\/([a-z]*)$/i);
  const matches = slash ? commands.filter((c) => c.name.startsWith(slash[1].toLowerCase())) : [];
  const runCommand = (command: Command) => {
    setInput('');
    setCommandCursor(0);
    command.run();
  };

  const onComposerKey = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (matches.length) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const step = e.key === 'ArrowDown' ? 1 : -1;
        setCommandCursor((c) => (c + step + matches.length) % matches.length);
        return;
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault();
        runCommand(matches[Math.min(commandCursor, matches.length - 1)]);
        return;
      }
      if (e.key === 'Escape') {
        setInput('');
        return;
      }
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  /* ----- Labels ----- */

  const route = settings.routing?.balanced || {};
  const model = lastMeta
    ? modelLabel(lastMeta.provider, lastMeta.model)
    : modelLabel(route.provider === 'auto' ? '' : route.provider, route.model);
  const noProvider = lastMeta ? isLocalOutput(lastMeta.provider) : !hasProvider(settings);

  const scopeLabel =
    scope === 'topic_group'
      ? projectGroups.find((g) => g.id === groupId)?.name || t('copilot.wholeProject')
      : scope === 'current_section' && activeSection
        ? activeSection.title
        : t(`copilot.scopes.${scope}`);

  const renderSources = (citations: CitationChip[]) => {
    const list = uniqueCitations(citations);
    if (!list.length) return null;
    return (
      <div className="mt-2 flex flex-wrap gap-1 [&>button]:mx-0">
        {list.map((c, i) => (
          <PageChip
            key={i}
            title={[c.paper_id !== paper.id && c.paper_title, c.snippet].filter(Boolean).join(': ')}
            onClick={() => openCitation(c)}
          >
            {[t('reader.pageN', { page: c.page_number }), c.section_title].filter(Boolean).join(' · ')}
          </PageChip>
        ))}
      </div>
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-10 shrink-0 items-center gap-2 pl-4 pr-2">
        <h2 className="text-[13px] font-semibold">Copilot</h2>
        <button
          type="button"
          data-tip={t('copilot.changeModel')}
          onClick={() => setSettingsOpen(true)}
          className={`min-w-0 truncate rounded-sm text-xs transition-colors hover:text-ink ${noProvider ? 'text-warn' : 'text-ink-3'}`}
        >
          {noProvider ? t('copilot.noProvider') : model || t('copilot.autoModel')}
        </button>
        {Boolean(messages?.length) && !tool && (
          <span className="ml-auto">
            <ConfirmDelete
              label={t('copilot.clearChat')}
              confirmLabel={t('copilot.confirmClear')}
              onConfirm={() => void clear()}
            />
          </span>
        )}
      </div>

      {tool ? (
        <InsightTool
          request={tool}
          paper={paper}
          lang={lang}
          onBack={() => setTool(null)}
          onBlocksChanged={onBlocksChanged}
        />
      ) : (
        <>
          <div
            ref={logRef}
            onScroll={(e) => {
              // Only scrolling up stops the follow; content growing below the fold must not.
              const el = e.currentTarget;
              if (el.scrollHeight - el.scrollTop - el.clientHeight < 48) followRef.current = true;
              else if (el.scrollTop < lastTopRef.current) followRef.current = false;
              lastTopRef.current = el.scrollTop;
            }}
            role="region"
            aria-label={t('copilot.conversation')}
            tabIndex={0}
            className="min-h-0 flex-1 overflow-y-auto px-4 pb-4"
          >
            <div ref={keepFollowing} className="flow-root">
              {messages === null && <SkeletonLines lines={4} className="pt-4" />}

              {empty && (
                <div className="pt-5">
                  {stub ? (
                    <p className="text-[13px] leading-relaxed text-ink-2">{t('copilot.stub')}</p>
                  ) : questions === null && holdQuestions ? (
                    <>
                      <p className="mb-2.5 text-[13px] leading-relaxed text-ink-2">{t('copilot.intro')}</p>
                      <Button
                        variant="link"
                        icon={<Sparkles className="size-3.5" />}
                        onClick={() => setWantsQuestions(true)}
                      >
                        {t('copilot.suggestQuestions')}
                      </Button>
                    </>
                  ) : questions === null ? (
                    <SkeletonLines lines={4} className="space-y-4" />
                  ) : (
                    <>
                      <p className="mb-1.5 text-xs text-ink-3">
                        {questions.length ? t('copilot.askAboutThis') : t('copilot.intro')}
                      </p>
                      {questions.map((q) => (
                        <button
                          key={q}
                          type="button"
                          onClick={() => void send(q)}
                          className="block w-full border-b border-line py-2.5 text-left text-[13.5px] leading-snug transition-colors last:border-0 hover:text-accent"
                        >
                          {q}
                        </button>
                      ))}
                    </>
                  )}
                  {!stub && (
                    <div className="-ml-2 mt-5 grid grid-cols-2 gap-x-1">
                      {commands
                        .filter((c) => ['diagram', 'critique', 'equations', 'table'].includes(c.name))
                        .map((c) => (
                          <button
                            key={c.name}
                            type="button"
                            onClick={c.run}
                            className="flex h-8 min-w-0 items-center gap-2 rounded-md px-2 text-left text-xs text-ink-2 transition-colors hover:bg-hover hover:text-ink"
                          >
                            <span className="text-ink-3">{c.icon}</span>
                            <span className="truncate">{c.label}</span>
                          </button>
                        ))}
                    </div>
                  )}
                </div>
              )}

              {messages?.map((msg, i) => {
                if (msg.role === 'user') {
                  const { quote: cited, question } = splitQuote(msg.content);
                  return (
                    <div key={msg.id} className="ml-8 mt-6 flex flex-col items-end first:mt-3">
                      <div className="min-w-0 max-w-full overflow-hidden rounded-xl bg-active px-3 py-2 text-[13.5px] leading-relaxed">
                        {cited && (
                          <blockquote className="mb-2 line-clamp-3 rounded-md bg-canvas/70 px-2 py-1.5 text-xs text-ink-2">
                            {cited}
                          </blockquote>
                        )}
                        <p className="whitespace-pre-wrap break-words">{question}</p>
                      </div>
                    </div>
                  );
                }
                const pinned = pinnedAnswers.has(msg.content);
                return (
                  <div key={msg.id} className="group mt-4 min-w-0 max-w-full">
                    <div className="min-w-0 max-w-full overflow-hidden">
                      <MarkdownRenderer
                        content={msg.content}
                        className="chat-prose"
                        onCitationClick={openInlinePage(msg.citations || [])}
                      />
                    </div>
                    {msg.stopped && (
                      <p className="mt-2 flex items-center gap-1.5 text-xs text-ink-3">
                        <Square className="size-2 fill-current" />
                        {t('copilot.stopped')}
                      </p>
                    )}
                    {renderSources(msg.citations)}
                    <div className="-ml-2 mt-1.5 flex items-center">
                      <Button
                        size="sm"
                        disabled={pinned}
                        icon={pinned ? <Check className="size-3.5 text-ok" /> : <Pin className="size-3.5" />}
                        onClick={() => void pin(msg, i)}
                      >
                        {pinned ? t('copilot.pinned') : t('copilot.pinToPaper')}
                      </Button>
                      <IconButton
                        label={t('app.copy')}
                        className="reveal"
                        onClick={() => void copy(msg)}
                      >
                        {copiedId === msg.id ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
                      </IconButton>
                    </div>
                  </div>
                );
              })}

              {live && (
                <div className="mt-4 min-w-0 max-w-full overflow-hidden" aria-live="polite" aria-busy="true">
                  {live.content ? (
                    <MarkdownRenderer
                      content={live.content}
                      streaming
                      className="chat-prose streaming"
                      onCitationClick={openInlinePage(live.meta?.citations || [])}
                    />
                  ) : (
                    <p className="animate-pulse text-[13px] text-ink-3">
                      {live.meta
                        ? t('copilot.readingPassages', { count: uniqueCitations(live.meta.citations).length })
                        : t('copilot.searching')}
                    </p>
                  )}
                </div>
              )}

              {failure && (
                <div
                  role={failure.stopped ? 'status' : 'alert'}
                  className={`fade-in mt-4 text-[13px] leading-relaxed ${failure.stopped ? '' : 'rounded-lg bg-bad/8 px-3.5 py-3'}`}
                >
                  <p className={failure.stopped ? 'text-ink-3' : 'break-words text-ink'}>{failure.message}</p>
                  <div className="mt-2 flex flex-wrap gap-4">
                    <Button variant="link" onClick={retry}>
                      {t('app.retry')}
                    </Button>
                    {!failure.stopped && (
                      <Button variant="link" onClick={() => setSettingsOpen(true)}>
                        {t('reader.checkProviders')}
                      </Button>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>

          <div className="relative shrink-0 px-3 pb-3">
            {matches.length > 0 && (
              <div
                role="listbox"
                aria-label={t('copilot.commands')}
                className="fade-up absolute inset-x-3 bottom-full z-panel mb-1.5 rounded-lg bg-elevated p-1 shadow-float"
              >
                {matches.map((c, i) => (
                  <MenuItem
                    key={c.name}
                    role="option"
                    aria-selected={i === commandCursor}
                    selected={i === commandCursor}
                    icon={c.icon}
                    hint={`/${c.name}`}
                    onPointerMove={() => setCommandCursor(i)}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => runCommand(c)}
                  >
                    {c.label}
                  </MenuItem>
                ))}
              </div>
            )}

            <div className="rounded-xl border border-line-strong bg-elevated transition-colors focus-within:border-accent">
              {(quote || visualCrop) && (
                <div className="space-y-2 px-3 pt-2.5">
                  {visualCrop && (
                    <div className="flex items-center gap-2.5 text-xs">
                      <img
                        src={visualCrop.imageBase64}
                        alt={t('copilot.scopes.visual_crop')}
                        className="h-11 max-w-28 rounded border border-line bg-white object-contain"
                      />
                      <span className="flex-1 text-ink-2">
                        {t('copilot.cropFrom', { page: visualCrop.pageNumber })}
                      </span>
                      <Button
                        variant="link"
                        size="sm"
                        icon={<FlaskConical className="size-3.5" />}
                        onClick={() =>
                          launchStudioLab({
                            kind: 'custom_lab',
                            scope_type: 'crop',
                            scope_ref: `p. ${visualCrop.pageNumber}`,
                            crop: visualCrop,
                          })
                        }
                      >
                        {t('studio.sendToStudio')}
                      </Button>
                      <IconButton label={t('copilot.removeCrop')} className="size-6" onClick={() => setVisualCrop(null)}>
                        <X className="size-3.5" />
                      </IconButton>
                    </div>
                  )}
                  {quote && (
                    <div className="flex items-start gap-2 text-xs">
                      <p className="line-clamp-2 flex-1 rounded-md bg-accent-soft px-2 py-1.5 leading-relaxed text-ink-2">
                        {quote}
                      </p>
                      <IconButton label={t('copilot.removeQuote')} className="size-6" onClick={() => setQuote('')}>
                        <X className="size-3.5" />
                      </IconButton>
                    </div>
                  )}
                </div>
              )}
              <textarea
                ref={inputRef}
                rows={1}
                value={input}
                onChange={(e) => {
                  setInput(e.target.value);
                  setCommandCursor(0);
                }}
                onFocus={() => setWantsQuestions(true)}
                onKeyDown={onComposerKey}
                placeholder={quote ? t('copilot.quotePlaceholder') : t('copilot.askPlaceholder')}
                aria-label={t('copilot.askPlaceholder')}
                className="field-sizing-content block max-h-44 min-h-11 w-full resize-none bg-transparent px-3 pb-1 pt-2.5 text-[13.5px] leading-relaxed"
              />
              <div className="flex items-center justify-between px-1.5 pb-1.5">
                <Popover
                  side="top"
                  className="w-64"
                  trigger={({ toggle, open }) => (
                    <button
                      type="button"
                      onClick={toggle}
                      aria-expanded={open}
                      data-tip={t('copilot.scope')}
                      className="flex h-7 min-w-0 max-w-52 items-center gap-1 rounded-md px-2 text-xs text-ink-2 transition-colors hover:bg-hover hover:text-ink"
                    >
                      <span className="truncate">{scopeLabel}</span>
                      <ChevronDown className="size-3 shrink-0" />
                    </button>
                  )}
                >
                  {(close) => {
                    const choose = (next: ChatScope, group = '') => () => {
                      setScope(next);
                      setGroupId(group);
                      close();
                      inputRef.current?.focus();
                    };
                    return (
                      <>
                        <MenuItem selected={scope === 'full_paper'} onClick={choose('full_paper')}>
                          {t('copilot.scopes.full_paper')}
                        </MenuItem>
                        <MenuItem
                          selected={scope === 'current_section'}
                          hint={activeSection?.title.slice(0, 18)}
                          onClick={choose('current_section')}
                        >
                          {t('copilot.scopes.current_section')}
                        </MenuItem>
                        <MenuItem
                          disabled={!visualCrop}
                          selected={scope === 'visual_crop'}
                          hint={visualCrop ? undefined : t('copilot.cropFirst')}
                          onClick={choose('visual_crop')}
                        >
                          {t('copilot.scopes.visual_crop')}
                        </MenuItem>
                        <div className="my-1 border-t border-line" />
                        {projectGroups.map((g) => (
                          <MenuItem
                            key={g.id}
                            icon={<span className="size-2 rounded-full" style={{ backgroundColor: g.color }} />}
                            selected={scope === 'topic_group' && groupId === g.id}
                            hint={String(g.paper_count)}
                            onClick={choose('topic_group', g.id)}
                          >
                            {g.name}
                          </MenuItem>
                        ))}
                        <MenuItem
                          selected={scope === 'topic_group' && !groupId}
                          onClick={choose('topic_group')}
                        >
                          {t('copilot.wholeProject')}
                        </MenuItem>
                      </>
                    );
                  }}
                </Popover>
                {live ? (
                  <button
                    type="button"
                    aria-label={t('copilot.stop')}
                    data-tip={t('copilot.stop')}
                    onClick={() => abortRef.current?.abort('stop' satisfies AbortReason)}
                    className="flex size-7 items-center press justify-center rounded-md bg-ink text-canvas"
                  >
                    <Square className="size-2.5 fill-current" />
                  </button>
                ) : (
                  <button
                    type="button"
                    aria-label={t('copilot.send')}
                    data-tip={t('copilot.send')}
                    data-tip-keys="Enter"
                    disabled={!input.trim() && !quote}
                    onClick={submit}
                    className="flex size-7 items-center press justify-center rounded-md bg-accent-solid text-white transition-[background-color,color,filter,transform] hover:enabled:brightness-110 disabled:bg-active disabled:text-ink-3"
                  >
                    <ArrowUp className="size-4" />
                  </button>
                )}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
