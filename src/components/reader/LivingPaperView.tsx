import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowRight, ChevronRight, Compass, Pencil, Plus, RefreshCw } from 'lucide-react';
import { api, isMissingEndpoint, shareInflight } from '../../services/api';
import { findInLibrary, isBackMatter, isLocalOutput, isMetadataOnly, isSubstantive } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type {
  LanguageCode,
  LivingBlock,
  Paper,
  PaperFigure,
  PaperReference,
  PaperSection,
  TokenBudgetMode,
  VisualPlanSlot,
} from '../../types/folia';
import { AttachPdfButton } from '../common/AttachPdfButton';
import { ErrorBoundary } from '../common/ErrorBoundary';
import { MarkdownRenderer } from '../common/MarkdownRenderer';
import { Button, ConfirmDelete, IconButton, PageChip, Segmented, SkeletonLines } from '../common/ui';
import { ExtraFigures, PaperFigureView } from './PaperFigures';
import { useVisualPlan, type VisualEntry } from './useVisualPlan';

// React Flow, ELK and Recharts only load once a visual is about to scroll into view.
const InlineVisualCard = lazy(() =>
  import('../copilot/InlineVisualCard').then((m) => ({ default: m.InlineVisualCard }))
);

const PinnedArtifact = lazy(() =>
  import('../copilot/PinnedArtifact').then((m) => ({ default: m.PinnedArtifact }))
);

type Density = 'scan' | 'guided' | 'notes';
type Level = 'scan' | 'guided';

interface LivingPaperViewProps {
  paper: Paper;
  sections: PaperSection[];
  blocks: LivingBlock[];
  references: PaperReference[];
  figures: PaperFigure[];
  /** False until sections and cached blocks have loaded, so nothing is generated twice. */
  ready: boolean;
  lang: LanguageCode;
  onLangChange: (lang: LanguageCode) => void;
  onBlocksChanged: () => Promise<void>;
  onJumpToPage: (page: number) => void;
}

const EMBEDDED_TYPES = ['pinned_qa', 'user_note', 'equation_breakdown', 'table_figure', 'studio_artifact'];
const BRIEF_FIELDS = [
  ['problem', 'reader.problem'],
  ['proposal', 'reader.proposal'],
  ['core_idea', 'reader.coreIdea'],
  ['key_results', 'reader.keyResults'],
] as const;

/** Sections written as soon as a paper opens; the rest wait for the reader. */
const AUTO_SECTIONS: Record<TokenBudgetMode, number> = { eco: 1, balanced: 2, auto: 4 };

/** Automatic preparation runs once per paper and language in a session, even if it fails. */
const autoPrepared = new Set<string>();

const readPref = <T extends string>(key: string, allowed: readonly T[], fallback: T): T => {
  const value = localStorage.getItem(key) as T | null;
  return value && allowed.includes(value) ? value : fallback;
};

function blockMarkdown(blk: LivingBlock): string {
  const c = blk.content;
  if (blk.block_type === 'pinned_qa') return c.answer || '';
  if (blk.block_type === 'table_figure') return (c.bullets || []).map((b: string) => `- ${b}`).join('\n');
  if (blk.block_type === 'equation_breakdown') {
    const latex = String(c.latex || '').replace(/^\s*\$+|\$+\s*$/g, '');
    const terms = (c.terms || []).map((tm: any) => `- $${String(tm.symbol).replace(/\$/g, '')}$ — ${tm.meaning}`);
    return [
      latex && `$$\n${latex}\n$$`,
      c.intuitive_summary,
      terms.join('\n'),
      c.pytorch_code && `\`\`\`python\n${c.pytorch_code}\n\`\`\``,
    ]
      .filter(Boolean)
      .join('\n\n');
  }
  return c.markdown || '';
}

/* ---------- Woven notes and pinned answers ---------- */

const EmbeddedBlock: React.FC<{
  block: LivingBlock;
  onChanged: () => Promise<void>;
  onJumpToPage: (page: number) => void;
}> = ({ block, onChanged, onJumpToPage }) => {
  const { t } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const [draft, setDraft] = useState<string | null>(null);
  const isNote = block.block_type === 'user_note';
  const editable = isNote || block.block_type === 'pinned_qa';
  const title = block.content.question || block.content.title;
  const citations = Array.isArray(block.content.citations) ? block.content.citations : [];
  const pages = [...new Map(citations.map((c: any) => [c.page_number, c])).values()] as any[];

  const guard = async (task: () => Promise<unknown>) => {
    try {
      await task();
      await onChanged();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const save = () =>
    guard(async () => {
      if (draft === null) return;
      const field = isNote ? 'markdown' : 'answer';
      await api.updateBlock(block.id, { content: { ...block.content, [field]: draft } });
      setDraft(null);
    });

  const isAgentPending = Boolean(block.created_by?.startsWith('agent:') && block.review_status === 'pending');

  return (
    <aside className={`group relative my-8 border-l-2 pl-5 ${isNote ? 'border-emerald-500' : 'border-accent'}`}>
      <div className="mb-1.5 flex min-h-7 items-start justify-between gap-3 font-sans">
        <div className="min-w-0">
          <p className="pt-1 text-sm font-semibold leading-snug">{title || t(`reader.blockTypes.${block.block_type}`)}</p>
          {isAgentPending && (
            <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-ink-3">
              <span className="font-mono text-accent">{t('agents.addedBy', { actor: block.created_by })}</span>
              <button
                type="button"
                className="text-ok hover:underline"
                onClick={() =>
                  void guard(async () => {
                    await api.reviewAgentContribution('living_block', block.id, 'accept');
                    void useFoliaStore.getState().refreshAgentBadge();
                  })
                }
              >
                {t('agents.accept')}
              </button>
              <button
                type="button"
                className="text-bad hover:underline"
                onClick={() =>
                  void guard(async () => {
                    await api.reviewAgentContribution('living_block', block.id, 'reject');
                    void useFoliaStore.getState().refreshAgentBadge();
                  })
                }
              >
                {t('agents.discard')}
              </button>
            </div>
          )}
        </div>
        {draft === null && (
          <div className="flex shrink-0 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
            {editable && (
              <IconButton label={t('reader.edit')} onClick={() => setDraft(blockMarkdown(block))}>
                <Pencil className="size-3.5" />
              </IconButton>
            )}
            <ConfirmDelete
              label={t('library.delete')}
              confirmLabel={t('library.confirmDelete')}
              onConfirm={() => void guard(() => api.deleteBlock(block.id))}
            />
          </div>
        )}
      </div>
      {draft !== null ? (
        <NoteEditor value={draft} onChange={setDraft} onCancel={() => setDraft(null)} onSave={() => void save()} />
      ) : (
        <>
          <MarkdownRenderer content={blockMarkdown(block)} onCitationClick={onJumpToPage} className="living-aside" />
          {pages.length > 0 && (
            <div className="mt-2.5 flex flex-wrap gap-y-1">
              {pages.map((c) => (
                <PageChip key={c.page_number} title={c.snippet} onClick={() => onJumpToPage(c.page_number || 1)}>
                  {[t('reader.pageN', { page: c.page_number }), c.section_title].filter(Boolean).join(' · ')}
                </PageChip>
              ))}
            </div>
          )}
        </>
      )}
    </aside>
  );
};

const NoteEditor: React.FC<{
  value: string;
  onChange: (v: string) => void;
  onSave: () => void;
  onCancel: () => void;
}> = ({ value, onChange, onSave, onCancel }) => {
  const { t } = useTranslation();
  return (
    <div className="font-sans">
      <textarea
        autoFocus
        rows={3}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') onCancel();
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) onSave();
        }}
        placeholder={t('reader.notePlaceholder')}
        aria-label={t('reader.userNote')}
        className="field-sizing-content block w-full resize-none bg-transparent text-[15px] leading-relaxed"
      />
      <div className="mt-2 flex gap-1.5">
        <Button variant="primary" className="h-7" disabled={!value.trim()} onClick={onSave}>
          {t('reader.save')}
        </Button>
        <Button className="h-7" onClick={onCancel}>
          {t('library.cancel')}
        </Button>
      </div>
    </div>
  );
};

/* ---------- Prerequisites ---------- */

const writtenDive = (pr: Record<string, any>): string => String(pr.deep_dive_markdown ?? '').trim();

const prerequisiteId = (pr: Record<string, any>, index: number): string => pr.id || `prereq-${index}`;

/** The model cites whatever it knows; only entries that resolve to a stored paper are called "in your library". */
const RelatedPapers: React.FC<{ entries: unknown; paperId: string }> = ({ entries, paperId }) => {
  const { t } = useTranslation();
  const allPapersById = useFoliaStore((s) => s.allPapersById);
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);

  const { owned, others } = useMemo(() => {
    const library = Object.values(allPapersById);
    const found = new Map<string, Paper>();
    const rest = new Set<string>();
    (Array.isArray(entries) ? entries : []).forEach((raw) => {
      const entry = String(raw ?? '').trim();
      const match = findInLibrary(entry, library);
      if (!match) {
        if (entry) rest.add(entry);
      } else if (match.id !== paperId) found.set(match.id, match); // the open paper is not its own prerequisite
    });
    return { owned: [...found.values()], others: [...rest] };
  }, [entries, allPapersById, paperId]);

  if (!owned.length && !others.length) return null;
  return (
    <div className="mt-3 space-y-1 font-sans text-[13px] leading-relaxed text-ink-2">
      {owned.length > 0 && (
        <p>
          <span className="text-ink-3">{t('reader.inYourLibrary')}</span>{' '}
          {owned.map((p, i) => (
            <React.Fragment key={p.id}>
              {i > 0 && '; '}
              <button
                type="button"
                title={t('reader.openInTab')}
                onClick={() => openPaperTab(p.id)}
                className="text-left text-accent hover:underline"
              >
                {p.title}
              </button>
            </React.Fragment>
          ))}
        </p>
      )}
      {others.length > 0 && (
        <p>
          <span className="text-ink-3">{t('reader.keyReferences')}</span> {others.join('; ')}
        </p>
      )}
    </div>
  );
};

interface DeepDive {
  status: 'loading' | 'ready' | 'error';
  markdown?: string;
}

/** Explanation of one prerequisite: the summary holds the place until the full text has been written. */
const PrerequisiteBody: React.FC<{
  prerequisite: Record<string, any>;
  dive: DeepDive | undefined;
  onRetry: () => void;
  onJumpToPage: (page: number) => void;
}> = ({ prerequisite, dive, onRetry, onJumpToPage }) => {
  const { t } = useTranslation();
  const markdown = writtenDive(prerequisite) || dive?.markdown;
  if (markdown) return <MarkdownRenderer content={markdown} onCitationClick={onJumpToPage} />;
  return (
    <>
      <MarkdownRenderer content={prerequisite.summary || ''} onCitationClick={onJumpToPage} />
      {dive?.status === 'error' ? (
        <p className="mt-3 font-sans text-[13px] text-ink-2">
          {t('reader.prerequisiteFailed')}{' '}
          <button type="button" className="text-accent hover:underline" onClick={onRetry}>
            {t('reader.prerequisiteRetry')}
          </button>
        </p>
      ) : (
        <div role="status" className="mt-4">
          <span className="sr-only">{t('reader.prerequisiteLoading')}</span>
          <SkeletonLines lines={3} />
        </div>
      )}
    </>
  );
};

/* ---------- Inline visuals ---------- */

/** Turns true, for good, once the section around `holderRef` comes near the viewport. */
function useNear(scrollRef: React.RefObject<HTMLDivElement | null>) {
  const holderRef = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);

  useEffect(() => {
    const holder = holderRef.current;
    if (near || !holder) return;
    // rootMargin only reaches past the edge of the scroller when the scroller itself is the root.
    const observer = new IntersectionObserver((hits) => hits.some((h) => h.isIntersecting) && setNear(true), {
      root: scrollRef.current,
      rootMargin: '500px',
    });
    observer.observe(holder.closest('[data-section]') || holder);
    return () => observer.disconnect();
  }, [near, scrollRef]);

  return { holderRef, near };
}

/** A Studio artifact the reader pinned here; it runs exactly as it does in the Studio. */
const PinnedSlot: React.FC<{
  block: LivingBlock;
  paper: Paper;
  lang: LanguageCode;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  onChanged: () => Promise<void>;
  onJumpToPage: (page: number) => void;
}> = ({ block, paper, lang, scrollRef, onChanged, onJumpToPage }) => {
  const { t } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const { holderRef, near } = useNear(scrollRef);

  const unpin = async () => {
    try {
      await api.deleteBlock(block.id);
      await onChanged();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  return (
    <div ref={holderRef} className="min-h-px">
      {near && (
        <ErrorBoundary fallback={null}>
          <Suspense fallback={<SkeletonLines lines={5} className="my-9 border-y border-line py-5" />}>
            <PinnedArtifact
              block={block}
              paper={paper}
              lang={lang}
              onUnpin={() => void unpin()}
              onJumpToPage={onJumpToPage}
            />
          </Suspense>
        </ErrorBoundary>
      )}
    </div>
  );
};

/** Holds a visual's place, and only loads or generates it once its section comes near the viewport. */
const VisualSlot: React.FC<{
  slot: VisualPlanSlot;
  entry: VisualEntry;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  /** The text comes first: nothing generates on its own until some of it is written. */
  textReady: boolean;
  /** Off when the token budget leaves this visual to the reader; cached ones show either way. */
  autoGenerate: boolean;
  lang: LanguageCode;
  onRequest: (slot: VisualPlanSlot, options: { force?: boolean; byReader?: boolean }) => Promise<void>;
  onJumpToPage: (page: number) => void;
}> = ({ slot, entry, scrollRef, textReady, autoGenerate, lang, onRequest, onJumpToPage }) => {
  const { holderRef, near } = useNear(scrollRef);

  const shouldGenerate = autoGenerate && near && textReady && entry.status === 'idle';
  useEffect(() => {
    if (shouldGenerate) void onRequest(slot, {});
  }, [shouldGenerate, slot, onRequest]);

  return (
    <div ref={holderRef} className="min-h-px">
      {near && (
        <ErrorBoundary fallback={null}>
          <Suspense fallback={<SkeletonLines lines={5} className="my-9 border-y border-line py-5" />}>
            <InlineVisualCard
              slot={slot}
              entry={entry}
              lang={lang}
              onRequest={(force) => void onRequest(slot, { force, byReader: true })}
              onJumpToPage={onJumpToPage}
            />
          </Suspense>
        </ErrorBoundary>
      )}
    </div>
  );
};

/* ---------- Living Paper ---------- */

export const LivingPaperView: React.FC<LivingPaperViewProps> = ({
  paper,
  sections,
  blocks,
  references,
  figures,
  ready,
  lang,
  onLangChange,
  onBlocksChanged,
  onJumpToPage,
}) => {
  const { t } = useTranslation();
  const { settings, setActiveSectionKey, setSettingsOpen, openDiscover, notify } = useFoliaStore();
  const pdfVersion = useFoliaStore((s) => s.pdfVersions[paper.id] || 0);
  const tokenBudgetMode: TokenBudgetMode = (settings.token_budget_mode as TokenBudgetMode) || 'balanced';

  const [preserveEnglish, setPreserveEnglish] = useState(Boolean(settings.preserve_english_terms ?? true));
  const [density, setDensity] = useState<Density>(() =>
    readPref('folia_density', ['scan', 'guided', 'notes'] as const, 'guided')
  );
  const [font, setFont] = useState<'serif' | 'sans'>(() =>
    readPref('folia_living_font', ['serif', 'sans'] as const, 'serif')
  );
  const [levels, setLevels] = useState<Record<string, Level>>({});
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  const [preBusy, setPreBusy] = useState(false);
  const [preFailed, setPreFailed] = useState(false);
  const [openPrereqs, setOpenPrereqs] = useState<Record<string, boolean>>({});
  const [dives, setDives] = useState<Record<string, DeepDive>>({});
  const [noteDraft, setNoteDraft] = useState<string | null>(null);
  const [showRefs, setShowRefs] = useState(false);
  const [targetRef, setTargetRef] = useState<number | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const stub = isMetadataOnly(paper);
  const preBlock = blocks.find((b) => b.block_type === 'pre_reading' && b.language === lang);
  const pre = preBlock?.content;
  const prerequisites = useMemo<Array<Record<string, any>>>(
    () => (Array.isArray(pre?.prerequisites) ? pre.prerequisites : []),
    [pre]
  );

  const cached = useMemo(() => {
    const map: Record<string, LivingBlock> = {};
    blocks.forEach((b) => {
      if (b.block_type === 'section_bullets' && b.language === lang) map[b.section_id] = b;
    });
    return map;
  }, [blocks, lang]);

  const body = useMemo(() => sections.filter((s) => !isBackMatter(s)), [sections]);
  const substantive = useMemo(() => sections.filter(isSubstantive), [sections]);
  const uncached = substantive.filter((s) => !cached[s.section_key]);

  const embedded = blocks.filter((b) => EMBEDDED_TYPES.includes(b.block_type));
  const bodyKeys = new Set(body.map((s) => s.section_key));
  const looseBlocks = embedded.filter((b) => !bodyKeys.has(b.section_id));

  const visuals = useVisualPlan(paper.id, lang, pdfVersion, ready && !stub);
  const textReady = Boolean(preBlock) || Object.keys(cached).length > 0;
  const extraFigures = figures.filter((f) => !bodyKeys.has(f.section_key));
  const looseSlots = visuals.slots.filter((s) => !bodyKeys.has(s.section_key));

  /* ----- Generation ----- */

  const loadBrief = useCallback(
    async (force = false) => {
      setPreBusy(true);
      setPreFailed(false);
      try {
        await shareInflight(`pre|${paper.id}|${lang}|${force}`, () =>
          api.generatePreReading(paper.id, { language: lang, preserve_english_terms: preserveEnglish, force })
        );
        await onBlocksChanged();
      } catch {
        setPreFailed(true);
      } finally {
        setPreBusy(false);
      }
    },
    [paper.id, lang, preserveEnglish, onBlocksChanged]
  );

  const prepare = useCallback(
    async (keys: string[], force = false) => {
      if (!keys.length) return;
      setBusy((prev) => new Set([...prev, ...keys]));
      const options = { language: lang, preserve_english_terms: preserveEnglish };
      const oneByOne = () =>
        Promise.all(keys.map((k) => api.generateSectionEasyRead(paper.id, k, { ...options, force })));
      try {
        await shareInflight(`prep|${paper.id}|${lang}|${force}|${keys.join()}`, async () => {
          if (force || keys.length === 1) return oneByOne();
          try {
            return await api.prepareSections(paper.id, { ...options, section_keys: keys });
          } catch (err) {
            if (isMissingEndpoint(err)) return oneByOne();
            throw err;
          }
        });
        await onBlocksChanged();
      } catch (err: any) {
        notify(err?.message || t('reader.prepareFailed'), 'error');
      } finally {
        setBusy((prev) => new Set([...prev].filter((k) => !keys.includes(k))));
      }
    },
    [paper.id, lang, preserveEnglish, onBlocksChanged, notify, t]
  );

  useEffect(() => {
    if (!ready || stub) return;
    const key = `${paper.id}|${lang}|${pdfVersion}`;
    if (autoPrepared.has(key)) return;
    const jobs: Array<Promise<void>> = [];
    if (!preBlock) jobs.push(loadBrief());
    const first = substantive.slice(0, AUTO_SECTIONS[tokenBudgetMode] ?? AUTO_SECTIONS.balanced).map((s) => s.section_key);
    if (first.length && !first.some((k) => cached[k])) jobs.push(prepare(first));
    void Promise.all(jobs).finally(() => autoPrepared.add(key));
    // Runs when the paper or language changes; block updates must not retrigger it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, stub, paper.id, lang, pdfVersion]);

  /** A regenerated brief can reuse an id for another concept, so its name and summary are part of the key. */
  const diveKey = useCallback(
    (pr: Record<string, any>, id: string) => [lang, id, pr.name, pr.summary].join('|'),
    [lang]
  );

  const loadDive = useCallback(
    async (pr: Record<string, any>, id: string) => {
      const key = diveKey(pr, id);
      const store = (dive: DeepDive) => setDives((prev) => ({ ...prev, [key]: dive }));
      store({ status: 'loading' });
      try {
        const res = await shareInflight(`prereq-dd|${paper.id}|${lang}|${id}`, () =>
          api.generatePrerequisiteDeepDive(paper.id, id, { language: lang, preserve_english_terms: preserveEnglish })
        );
        const markdown = (res.deep_dive_markdown || '').trim();
        store(markdown ? { status: 'ready', markdown } : { status: 'error' });
      } catch {
        store({ status: 'error' });
        return;
      }
      // The text is already on screen; a failed refresh only means the stored copy is read next time.
      await onBlocksChanged().catch(() => {});
    },
    [paper.id, lang, preserveEnglish, onBlocksChanged, diveKey]
  );

  // Covers expanding a prerequisite and also changing language or rewriting the brief while one is open.
  useEffect(() => {
    prerequisites.forEach((pr, i) => {
      const id = prerequisiteId(pr, i);
      if (openPrereqs[id] && !writtenDive(pr) && !dives[diveKey(pr, id)]) void loadDive(pr, id);
    });
  }, [prerequisites, openPrereqs, dives, diveKey, loadDive]);

  const prepareAll = async () => {
    const keys = uncached.map((s) => s.section_key).filter((k) => !busy.has(k));
    // Batches of four, so finished sections appear as they are ready.
    for (let i = 0; i < keys.length; i += 4) await prepare(keys.slice(i, i + 4));
  };

  /* ----- Interaction ----- */

  const chooseDensity = (next: Density) => {
    setDensity(next);
    setLevels({});
    localStorage.setItem('folia_density', next);
  };

  const toggleFont = () => {
    const next = font === 'serif' ? 'sans' : 'serif';
    setFont(next);
    localStorage.setItem('folia_living_font', next);
  };

  const saveNote = async () => {
    const markdown = noteDraft?.trim();
    if (!markdown) return;
    try {
      await api.createBlock(paper.id, {
        section_id: '',
        block_type: 'user_note',
        language: lang,
        content: { title: '', markdown },
      });
      setNoteDraft(null);
      await onBlocksChanged();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const openReference = useCallback((number: number) => {
    setShowRefs(true);
    setTargetRef(number);
  }, []);
  const refHandler = references.length ? openReference : undefined;

  useEffect(() => {
    if (!showRefs || targetRef === null) return;
    document.getElementById(`living-ref-${targetRef}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [showRefs, targetRef]);

  const trackSection = () => {
    const root = scrollRef.current;
    if (!root) return;
    const edge = root.getBoundingClientRect().top + 140;
    let current: string | null = null;
    root.querySelectorAll<HTMLElement>('[data-section]').forEach((el) => {
      if (el.getBoundingClientRect().top <= edge) current = el.dataset.section!;
    });
    if (current && current !== useFoliaStore.getState().activeSectionKey) setActiveSectionKey(current);
  };

  const renderEmbedded = (list: LivingBlock[]) =>
    list.map((b) =>
      b.block_type === 'studio_artifact' ? (
        <PinnedSlot
          key={b.id}
          block={b}
          paper={paper}
          lang={lang}
          scrollRef={scrollRef}
          onChanged={onBlocksChanged}
          onJumpToPage={onJumpToPage}
        />
      ) : (
        <EmbeddedBlock key={b.id} block={b} onChanged={onBlocksChanged} onJumpToPage={onJumpToPage} />
      )
    );

  const renderVisuals = (list: VisualPlanSlot[]) =>
    list.map((slot) => (
      <VisualSlot
        key={`${lang}|${slot.slot_id}`}
        slot={slot}
        entry={visuals.entries[slot.slot_id]}
        scrollRef={scrollRef}
        textReady={textReady}
        autoGenerate={tokenBudgetMode === 'auto' || (tokenBudgetMode !== 'eco' && visuals.slots[0] === slot)}
        lang={lang}
        onRequest={visuals.request}
        onJumpToPage={onJumpToPage}
      />
    ));

  const renderSection = (sec: PaperSection) => {
    const block = cached[sec.section_key];
    const isBusy = busy.has(sec.section_key);
    const level: Level = levels[sec.section_key] || (density === 'scan' ? 'scan' : 'guided');
    const c = block?.content;
    const bullets: string[] = c?.level1_bullets || [];
    const pages = sec.page_end > sec.page_start ? `${sec.page_start}–${sec.page_end}` : `${sec.page_start}`;

    return (
      <section
        key={sec.id}
        id={`living-${sec.section_key}`}
        data-section={sec.section_key}
        className="group/sec scroll-mt-6 pt-11"
      >
        <div className="mb-3 flex items-baseline justify-between gap-4">
          <h2 className={`text-balance font-semibold leading-snug tracking-[-0.01em] ${sec.level > 1 ? 'text-[1.15rem]' : 'text-[1.4rem]'}`}>
            {c?.title || sec.title}
          </h2>
          <div className="flex shrink-0 items-center gap-3 font-sans text-xs text-ink-3">
            {block && (
              <span className="flex items-center gap-3 opacity-0 transition-opacity focus-within:opacity-100 group-hover/sec:opacity-100">
                <button
                  type="button"
                  aria-label={t('reader.regenerate')}
                  title={t('reader.regenerate')}
                  disabled={isBusy}
                  onClick={() => void prepare([sec.section_key], true)}
                  className="hover:text-ink"
                >
                  <RefreshCw className={`size-3 ${isBusy ? 'animate-spin' : ''}`} />
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setLevels((p) => ({ ...p, [sec.section_key]: level === 'scan' ? 'guided' : 'scan' }))
                  }
                  className="hover:text-ink"
                >
                  {level === 'scan' ? t('reader.readFull') : t('reader.showBullets')}
                </button>
              </span>
            )}
            <button
              type="button"
              title={t('reader.jumpToPdf')}
              onClick={() => onJumpToPage(sec.page_start)}
              className="tabular-nums hover:text-accent"
            >
              p. {pages}
            </button>
          </div>
        </div>

        {block ? (
          level === 'scan' ? (
            <MarkdownRenderer
              content={bullets.map((b) => `- ${b.replace(/\n+/g, ' ')}`).join('\n')}
              onCitationClick={onJumpToPage}
              onRefNumberClick={refHandler}
            />
          ) : (
            <MarkdownRenderer
              content={c?.level2_markdown || ''}
              onCitationClick={onJumpToPage}
              onRefNumberClick={refHandler}
            />
          )
        ) : isBusy ? (
          <SkeletonLines lines={4} className="py-1.5" />
        ) : isSubstantive(sec) ? (
          <Button variant="link" className="font-sans" onClick={() => void prepare([sec.section_key])}>
            {t('reader.generateSection')} <ArrowRight className="size-3.5" />
          </Button>
        ) : (
          sec.content.trim() && <p className="editorial-prose text-ink-2">{sec.content.trim()}</p>
        )}

        {level === 'guided' && (
          <>
            {figures
              .filter((f) => f.section_key === sec.section_key)
              .map((f) => (
                <PaperFigureView key={f.id} figure={f} version={pdfVersion} onJumpToPage={onJumpToPage} />
              ))}
            {renderVisuals(visuals.slots.filter((s) => s.section_key === sec.section_key))}
          </>
        )}

        {renderEmbedded(embedded.filter((b) => b.section_id === sec.section_key))}
      </section>
    );
  };

  const byline = [paper.venue, paper.year].filter(Boolean).join(' · ');
  const novelty = pre?.novelty_delta;
  const withoutAi =
    isLocalOutput(pre?.generated_by) ||
    substantive.some((s) => isLocalOutput(cached[s.section_key]?.content.generated_by));

  return (
    <div className="@container flex h-full min-h-0 flex-col">
      <div className="flex h-10 shrink-0 items-center gap-2 border-b border-line px-3">
        <Segmented<LanguageCode>
          label={t('reader.readingLanguage')}
          value={lang}
          onChange={onLangChange}
          options={[
            { id: 'en', label: 'EN' },
            { id: 'es', label: 'ES' },
          ]}
        />
        {lang === 'es' && (
          <button
            type="button"
            aria-pressed={preserveEnglish}
            title={t('reader.preserveEnglishHint')}
            onClick={() => setPreserveEnglish((v) => !v)}
            className={`hidden h-7 items-center rounded-md px-2 text-xs @lg:inline-flex ${
              preserveEnglish ? 'font-medium text-accent' : 'text-ink-3 hover:text-ink'
            }`}
          >
            {t('reader.preserveEnglish')}
          </button>
        )}
        <Segmented<Density>
          className="mx-auto"
          label={t('reader.density')}
          value={density}
          onChange={chooseDensity}
          options={[
            { id: 'scan', label: t('reader.scan') },
            { id: 'guided', label: t('reader.guided') },
            { id: 'notes', label: t('reader.notes') },
          ]}
        />
        <IconButton label={font === 'serif' ? t('reader.useSans') : t('reader.useSerif')} onClick={toggleFont}>
          <span className={`text-[15px] leading-none ${font === 'serif' ? 'font-serif' : 'font-sans'}`}>Aa</span>
        </IconButton>
        <IconButton label={t('reader.addNote')} onClick={() => setNoteDraft((d) => d ?? '')}>
          <Plus className="size-4" />
        </IconButton>
      </div>

      <div ref={scrollRef} onScroll={trackSection} className="min-h-0 flex-1 overflow-y-auto">
        <article
          lang={lang}
          className={`mx-auto max-w-[calc(68ch+5rem)] px-6 pb-32 pt-10 @lg:px-10 ${
            font === 'serif' ? 'font-serif-read text-[1.0625rem]' : 'font-sans'
          }`}
        >
          <header>
            <h1 className="text-balance text-[1.7rem] font-semibold leading-[1.18] tracking-[-0.018em] @xl:text-[2.1rem]">
              {paper.title}
            </h1>
            <p className="mt-3.5 font-sans text-sm leading-relaxed text-ink-2">
              {paper.authors.join(', ') || t('library.unknownAuthors')}
              {byline && <span className="block text-ink-3">{byline}</span>}
            </p>
            <button
              type="button"
              onClick={() =>
                openDiscover({
                  library_paper_id: paper.id,
                  title: paper.title,
                  doi: paper.doi,
                  arxiv_id: paper.arxiv_id,
                  relation: 'citations',
                })
              }
              className="mt-2 inline-flex items-center gap-1.5 font-sans text-xs text-ink-3 transition-colors hover:text-accent"
            >
              <Compass className="size-3.5" />
              {t('discover.citationsAndRelated')}
            </button>
            {withoutAi && !stub && (
              <p className="mt-4 font-sans text-[13px] leading-relaxed text-ink-2">
                {t('reader.withoutAi')}{' '}
                <button type="button" className="text-accent hover:underline" onClick={() => setSettingsOpen(true)}>
                  {t('reader.checkProviders')}
                </button>
              </p>
            )}
          </header>

          {noteDraft !== null && (
            <div className="my-8 border-l-2 border-emerald-500 pl-5">
              <NoteEditor
                value={noteDraft}
                onChange={setNoteDraft}
                onSave={() => void saveNote()}
                onCancel={() => setNoteDraft(null)}
              />
            </div>
          )}

          {density === 'notes' ? (
            <div className="pt-6">
              {embedded.length ? (
                renderEmbedded(embedded)
              ) : (
                <p className="py-6 font-sans text-sm leading-relaxed text-ink-2">{t('reader.noNotes')}</p>
              )}
            </div>
          ) : stub ? (
            <div className="mt-10 border-t border-line pt-6 font-sans text-sm leading-relaxed text-ink-2">
              <p className="mb-3 max-w-[56ch]">{t('reader.stubLiving')}</p>
              <AttachPdfButton paperId={paper.id} />
              {renderEmbedded(embedded)}
            </div>
          ) : (
            <>
              {/* Brief */}
              <section className="group/brief mt-10" aria-busy={preBusy}>
                <div className="mb-4 flex items-baseline justify-between font-sans">
                  <h2 className="text-sm font-semibold">{t('reader.brief')}</h2>
                  {pre && (
                    <button
                      type="button"
                      disabled={preBusy}
                      onClick={() => void loadBrief(true)}
                      className="inline-flex items-center gap-1.5 text-xs text-ink-3 opacity-0 transition-opacity hover:text-ink focus-visible:opacity-100 disabled:opacity-100 group-hover/brief:opacity-100"
                    >
                      <RefreshCw className={`size-3 ${preBusy ? 'animate-spin' : ''}`} />
                      {t('reader.regenerate')}
                    </button>
                  )}
                </div>

                {pre ? (
                  <>
                    <div className="grid items-start gap-x-8 gap-y-6 @lg:grid-cols-2">
                      {BRIEF_FIELDS.map(([field, label]) =>
                        pre.plain_language_brief?.[field] ? (
                          <div key={field} className="border-l border-accent/45 pl-4">
                            <h3 className="mb-1 font-sans text-xs font-medium text-accent">{t(label)}</h3>
                            <MarkdownRenderer
                              content={pre.plain_language_brief[field]}
                              onCitationClick={onJumpToPage}
                              className="!text-[0.98rem] !leading-[1.58]"
                            />
                          </div>
                        ) : null
                      )}
                    </div>

                    {novelty && (novelty.before || novelty.now) && (
                      <div className="mt-10 border-t border-line pt-6">
                        <h2 className="mb-3 font-sans text-sm font-semibold">{t('reader.noveltyDelta')}</h2>
                        {novelty.key_shift && (
                          <p className="mb-4 text-balance text-[1.15rem] leading-snug">{novelty.key_shift}</p>
                        )}
                        <div className="grid gap-4 text-[0.98rem] leading-[1.58] @lg:grid-cols-[1fr_auto_1fr] @lg:gap-5">
                          <div className="text-ink-2">
                            <h3 className="mb-1 font-sans text-xs text-ink-3">{t('reader.before')}</h3>
                            <MarkdownRenderer content={novelty.before} className="!text-[0.98rem] !leading-[1.58] !text-ink-2" onCitationClick={onJumpToPage} />
                          </div>
                          <ArrowRight className="hidden size-4 self-center text-ink-3 @lg:block" aria-hidden />
                          <div>
                            <h3 className="mb-1 font-sans text-xs text-ink-3">{t('reader.now')}</h3>
                            <MarkdownRenderer content={novelty.now} className="!text-[0.98rem] !leading-[1.58]" onCitationClick={onJumpToPage} />
                          </div>
                        </div>
                      </div>
                    )}

                    {prerequisites.length > 0 && (
                      <div className="mt-10">
                        <h2 className="mb-1.5 font-sans text-sm font-semibold">{t('reader.prerequisites')}</h2>
                        {prerequisites.map((pr, i) => {
                          const key = prerequisiteId(pr, i);
                          const open = Boolean(openPrereqs[key]);
                          return (
                            <div key={key} className="border-b border-line last:border-0">
                              <button
                                type="button"
                                aria-expanded={open}
                                onClick={() => setOpenPrereqs((p) => ({ ...p, [key]: !open }))}
                                className="group/pr flex w-full items-start gap-2.5 py-3 text-left"
                              >
                                <ChevronRight
                                  className={`mt-1.5 size-3.5 shrink-0 text-ink-3 transition-transform ${open ? 'rotate-90' : ''}`}
                                />
                                <span className="min-w-0">
                                  <span className="font-medium group-hover/pr:text-accent">{pr.name}</span>
                                  {!open && pr.summary && (
                                    <span className="mt-0.5 block text-[0.95rem] leading-snug text-ink-2">
                                      {pr.summary}
                                    </span>
                                  )}
                                </span>
                              </button>
                              {open && (
                                <div className="fade-up pb-6 pl-6">
                                  <PrerequisiteBody
                                    prerequisite={pr}
                                    dive={dives[diveKey(pr, key)]}
                                    onRetry={() => void loadDive(pr, key)}
                                    onJumpToPage={onJumpToPage}
                                  />
                                  <RelatedPapers entries={pr.related_papers} paperId={paper.id} />
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </>
                ) : preFailed ? (
                  <p className="font-sans text-sm text-ink-2">
                    {t('reader.briefFailed')}{' '}
                    <button type="button" className="text-accent hover:underline" onClick={() => void loadBrief()}>
                      {t('app.retry')}
                    </button>
                  </p>
                ) : (
                  <div className="grid gap-x-8 gap-y-8 @lg:grid-cols-2">
                    {BRIEF_FIELDS.map(([field]) => (
                      <SkeletonLines key={field} lines={4} />
                    ))}
                  </div>
                )}
              </section>

              {/* Sections */}
              {uncached.length > 0 && Object.keys(cached).length > 0 && (
                <div className="mt-12 flex items-center justify-between gap-4 border-t border-line pt-3 font-sans text-[13px] text-ink-2">
                  <span>
                    {t('reader.preparedCount', {
                      done: substantive.length - uncached.length,
                      total: substantive.length,
                    })}
                  </span>
                  <Button variant="link" busy={busy.size > 0} onClick={() => void prepareAll()}>
                    {busy.size > 0 ? t('reader.preparing') : t('reader.prepareAll')}
                  </Button>
                </div>
              )}
              {body.map(renderSection)}
              {density === 'guided' && renderVisuals(looseSlots)}
              {looseBlocks.length > 0 && <div className="pt-6">{renderEmbedded(looseBlocks)}</div>}
            </>
          )}

          {density === 'guided' && !stub && (
            <ExtraFigures figures={extraFigures} version={pdfVersion} onJumpToPage={onJumpToPage} />
          )}

          {references.length > 0 && density !== 'notes' && (
            <section className="mt-14 border-t border-line pt-3 font-sans">
              <button
                type="button"
                aria-expanded={showRefs}
                onClick={() => setShowRefs((v) => !v)}
                className="flex w-full items-center gap-2.5 py-2 text-left text-sm font-semibold hover:text-accent"
              >
                <ChevronRight className={`size-3.5 text-ink-3 transition-transform ${showRefs ? 'rotate-90' : ''}`} />
                {t('reader.references')}
                <span className="font-normal tabular-nums text-ink-3">{references.length}</span>
              </button>
              {showRefs && (
                <ol className="mt-1 text-[13px] leading-relaxed text-ink-2">
                  {references.map((r) => (
                    <li
                      key={r.number}
                      id={`living-ref-${r.number}`}
                      className={`flex gap-3 rounded px-1 py-1.5 ${targetRef === r.number ? 'bg-accent-soft text-ink' : ''}`}
                    >
                      <span className="w-7 shrink-0 text-right tabular-nums text-ink-3">{r.number}</span>
                      <span className="min-w-0 break-words">{r.raw}</span>
                    </li>
                  ))}
                </ol>
              )}
            </section>
          )}
        </article>
      </div>
    </div>
  );
};
