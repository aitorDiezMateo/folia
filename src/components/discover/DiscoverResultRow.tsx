import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, ChevronDown, ChevronUp, ExternalLink, GitBranch, Loader2, Plus } from 'lucide-react';
import type {
  DiscoverCandidate,
  DiscoverGraphRelation,
  DiscoverPdfStatus,
  DiscoverReasonKind,
  DiscoverSource,
} from '../../types/folia';
import { Button } from '../common/ui';

interface DiscoverResultRowProps {
  candidate: DiscoverCandidate;
  matchedPaperId: string | null;
  inLibrary: boolean;
  importing: boolean;
  onImport: (candidate: DiscoverCandidate) => void;
  onOpenPaper: (paperId: string) => void;
  onExploreGraph: (candidate: DiscoverCandidate, relation: DiscoverGraphRelation) => void;
}

const SOURCE_LABELS: Record<DiscoverSource, string> = {
  openalex: 'OpenAlex',
  semantic_scholar: 'S2',
  arxiv: 'arXiv',
};

const PDF_BADGE_STYLE: Record<DiscoverPdfStatus, string> = {
  direct: 'bg-ok/12 text-ok',
  unpaywall_possible: 'bg-accent-soft text-accent',
  paywall: 'bg-hover text-ink-3',
};

const REASON_KEY: Record<DiscoverReasonKind, string> = {
  builds_on: 'discover.reasonBuildsOn',
  fills_gap: 'discover.reasonFillsGap',
  seminal: 'discover.reasonSeminal',
  recent_advance: 'discover.reasonRecent',
};

function candidateExternalUrl(candidate: DiscoverCandidate): string {
  const raw = (candidate.url || '').trim();
  if (/^https?:\/\//i.test(raw)) return raw;
  const doi = (candidate.doi || '').replace(/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)/i, '').trim();
  if (doi) return `https://doi.org/${doi}`;
  const arxiv = (candidate.arxiv_id || '').replace(/^arxiv:\s*/i, '').trim();
  if (arxiv) return `https://arxiv.org/abs/${arxiv}`;
  return '';
}

export const DiscoverResultRow: React.FC<DiscoverResultRowProps> = ({
  candidate,
  matchedPaperId,
  inLibrary,
  importing,
  onImport,
  onOpenPaper,
  onExploreGraph,
}) => {
  const { t, i18n } = useTranslation();
  const [expanded, setExpanded] = useState(false);

  const authorsList = candidate.authors || [];
  const authors =
    authorsList.length > 0
      ? authorsList.slice(0, 4).join(', ') + (authorsList.length > 4 ? ' et al.' : '')
      : t('discover.unknownAuthors');

  const formattedCitations =
    candidate.citation_count > 0
      ? t('discover.citations', {
          count: candidate.citation_count,
          formatted: new Intl.NumberFormat(i18n.language).format(candidate.citation_count),
        })
      : null;

  const pdfLabel =
    candidate.pdf_status === 'direct'
      ? t('discover.pdfDirect')
      : candidate.pdf_status === 'unpaywall_possible'
        ? t('discover.pdfOa')
        : t('discover.pdfPaywall');

  const pdfHint =
    candidate.pdf_status === 'direct'
      ? t('discover.pdfDirectHint')
      : candidate.pdf_status === 'unpaywall_possible'
        ? t('discover.pdfOaHint')
        : t('discover.pdfPaywallHint');

  const summaryLine = (candidate.why_relevant || candidate.tldr || '').trim();
  const externalUrl = candidateExternalUrl(candidate);
  const hasAbstract = Boolean(candidate.abstract?.trim());

  const metaParts = [
    candidate.year ? String(candidate.year) : '',
    candidate.venue || '',
    formattedCitations || '',
  ].filter(Boolean);

  return (
    <article className="-mx-4 border-b border-line px-4 py-5 transition-colors last:border-0 hover:bg-hover/60">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-3">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          {metaParts.length > 0 && <span className="tabular-nums">{metaParts.join(' · ')}</span>}
          {candidate.sources.length > 0 && (
            <span className="inline-flex items-center gap-1.5">
              {metaParts.length > 0 && <span aria-hidden>·</span>}
              {candidate.sources.map((src) => (
                <span
                  key={src}
                  className="rounded bg-hover px-1.5 py-0.5 text-[11px] font-medium text-ink-2"
                >
                  {SOURCE_LABELS[src] || src}
                </span>
              ))}
            </span>
          )}
          {candidate.match_type === 'direct' && (
            <span className="rounded bg-ok/12 px-1.5 py-0.5 text-[11px] font-medium text-ok">
              {t('discover.matchDirect')}
            </span>
          )}
          {candidate.match_type === 'adjacent' && (
            <span className="rounded bg-warn/12 px-1.5 py-0.5 text-[11px] font-medium text-warn">
              {t('discover.matchAdjacent')}
            </span>
          )}
          {!candidate.match_type && candidate.reason_kind && REASON_KEY[candidate.reason_kind] && (
            <span className="rounded bg-accent-soft px-1.5 py-0.5 text-[11px] font-medium text-accent">
              {t(REASON_KEY[candidate.reason_kind])}
            </span>
          )}
        </div>
        <span
          title={pdfHint}
          className={`inline-flex shrink-0 items-center rounded px-1.5 py-0.5 text-[11px] font-medium ${PDF_BADGE_STYLE[candidate.pdf_status]}`}
        >
          {pdfLabel}
        </span>
      </div>

      <h3 className="mt-1.5 text-[15.5px] font-semibold leading-snug">
        {hasAbstract ? (
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            className="inline-block min-h-[24px] text-left transition-colors hover:text-accent"
          >
            {candidate.title}
          </button>
        ) : (
          <span>{candidate.title}</span>
        )}
      </h3>

      <p className="mt-1 text-[13px] leading-relaxed text-ink-2">{authors}</p>

      {summaryLine && (
        <p
          title={summaryLine}
          className={`mt-2 max-w-[78ch] border-l-2 border-accent/40 pl-2.5 text-[13px] leading-relaxed text-ink-2 ${
            expanded ? '' : 'line-clamp-2'
          }`}
        >
          {summaryLine}
        </p>
      )}

      {expanded && hasAbstract && (
        <p className="fade-up mt-3 max-w-[78ch] text-sm leading-relaxed text-ink-2">
          {candidate.abstract.trim()}
        </p>
      )}

      <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px]">
        {inLibrary ? (
          <span className="inline-flex min-h-[28px] items-center gap-2">
            <span className="inline-flex items-center gap-1 text-xs font-medium text-ok">
              <Check className="size-3.5" />
              {t('discover.inLibrary')}
            </span>
            {matchedPaperId && (
              <>
                <span aria-hidden className="text-xs text-ink-3">
                  ·
                </span>
                <Button
                  variant="link"
                  className="-mx-1.5 min-h-[28px] px-1.5 py-0 text-xs"
                  onClick={() => onOpenPaper(matchedPaperId)}
                >
                  {t('discover.open')}
                </Button>
              </>
            )}
          </span>
        ) : (
          <button
            type="button"
            disabled={importing}
            onClick={() => onImport(candidate)}
            className="-mx-1.5 inline-flex min-h-[28px] items-center gap-1 rounded px-1.5 text-xs font-medium text-accent transition-colors hover:bg-hover hover:underline underline-offset-3 disabled:opacity-50"
          >
            {importing ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
            {importing ? t('discover.importing') : t('discover.import')}
          </button>
        )}

        <span className="inline-flex items-center gap-3 text-xs text-ink-2">
          <button
            type="button"
            onClick={() => onExploreGraph(candidate, 'citations')}
            className="-mx-1.5 inline-flex min-h-[28px] items-center gap-1 rounded px-1.5 transition-colors hover:bg-hover hover:text-ink"
          >
            <GitBranch className="size-3 text-ink-3" />
            {t('discover.citedBy')}
          </button>
          <button
            type="button"
            onClick={() => onExploreGraph(candidate, 'references')}
            className="-mx-1.5 inline-flex min-h-[28px] items-center rounded px-1.5 transition-colors hover:bg-hover hover:text-ink"
          >
            {t('discover.references')}
          </button>
          <button
            type="button"
            onClick={() => onExploreGraph(candidate, 'related')}
            className="-mx-1.5 inline-flex min-h-[28px] items-center rounded px-1.5 transition-colors hover:bg-hover hover:text-ink"
          >
            {t('discover.related')}
          </button>
        </span>

        {hasAbstract && (
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            className="-mx-1.5 inline-flex min-h-[28px] items-center gap-0.5 rounded px-1.5 text-xs text-ink-3 transition-colors hover:bg-hover hover:text-ink"
          >
            {expanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
            {expanded ? t('discover.hideAbstract') : t('discover.showAbstract')}
          </button>
        )}

        {externalUrl && (
          <a
            href={externalUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="-mx-1.5 ml-auto inline-flex min-h-[28px] items-center gap-1 rounded px-1.5 text-xs text-ink-3 transition-colors hover:bg-hover hover:text-accent"
          >
            {t('discover.openSource')}
            <ExternalLink className="size-3" />
          </a>
        )}
      </div>
    </article>
  );
};
