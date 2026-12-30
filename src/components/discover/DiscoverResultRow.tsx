import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, ChevronDown, ExternalLink, FileCheck, FileLock, FileSearch, GitBranch, Plus } from 'lucide-react';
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

const PDF_ICON: Record<DiscoverPdfStatus, React.ReactNode> = {
  direct: <FileCheck className="size-3.5 text-ok" />,
  unpaywall_possible: <FileSearch className="size-3.5" />,
  paywall: <FileLock className="size-3.5" />,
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
  const passages = (candidate.passages || []).filter((p) => p.text.trim()).slice(0, 2);

  const metaParts = [
    [candidate.venue, candidate.year].filter(Boolean).join(', '),
    formattedCitations || '',
    candidate.sources.map((src) => SOURCE_LABELS[src] || src).join(', '),
  ].filter(Boolean);

  const reason =
    candidate.match_type === 'direct'
      ? { label: t('discover.matchDirect'), tone: 'text-ok' }
      : candidate.match_type === 'adjacent'
        ? { label: t('discover.matchAdjacent'), tone: 'text-warn' }
        : candidate.reason_kind && REASON_KEY[candidate.reason_kind]
          ? { label: t(REASON_KEY[candidate.reason_kind]), tone: 'text-ink-2' }
          : null;

  return (
    <article className="-mx-4 border-b border-line px-4 py-5 transition-colors last:border-0 hover:bg-hover">
      <div className="flex items-baseline justify-between gap-4">
        <h2 className="min-w-0 text-[15.5px] font-semibold leading-snug">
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
            candidate.title
          )}
        </h2>
        {reason && <span className={`shrink-0 text-xs font-medium ${reason.tone}`}>{reason.label}</span>}
      </div>

      <p className="mt-1 text-[13px] leading-relaxed text-ink-2">{authors}</p>
      {metaParts.length > 0 && (
        <p className="mt-0.5 flex flex-wrap gap-x-4 text-[13px] tabular-nums leading-relaxed text-ink-3">
          {metaParts.map((part) => (
            <span key={part}>{part}</span>
          ))}
        </p>
      )}

      {summaryLine && (
        <p className={`mt-2 max-w-[78ch] text-sm leading-relaxed text-ink ${expanded ? '' : 'line-clamp-2'}`}>
          {summaryLine}
        </p>
      )}

      {passages.length > 0 && (
        <div className="mt-2.5 max-w-[78ch] space-y-1.5 border-l border-line-strong pl-3">
          <p className="text-xs font-medium text-ink-2">{t('discover.passages')}</p>
          {passages.map((passage) => (
            <blockquote key={passage.text} className="text-[13px] leading-relaxed text-ink-2">
              <p className={expanded ? '' : 'line-clamp-2'}>{passage.text}</p>
              {passage.section && <footer className="text-xs text-ink-3">{passage.section}</footer>}
            </blockquote>
          ))}
        </div>
      )}

      {expanded && hasAbstract && (
        <p className="fade-up mt-2.5 max-w-[78ch] text-sm leading-relaxed text-ink-2">{candidate.abstract.trim()}</p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-1 gap-y-1.5">
        {inLibrary ? (
          <span className="mr-2 inline-flex h-7 items-center gap-3 text-xs">
            <span className="inline-flex items-center gap-1 font-medium text-ok">
              <Check className="size-3.5" />
              {t('discover.inLibrary')}
            </span>
            {matchedPaperId && (
              <Button variant="link" size="sm" onClick={() => onOpenPaper(matchedPaperId)}>
                {t('discover.open')}
              </Button>
            )}
          </span>
        ) : (
          <Button
            variant="outline"
            size="sm"
            busy={importing}
            icon={<Plus className="size-3.5" />}
            className="mr-1.5"
            onClick={() => onImport(candidate)}
          >
            {importing ? t('discover.importing') : t('discover.import')}
          </Button>
        )}

        <Button size="sm" icon={<GitBranch className="size-3.5" />} onClick={() => onExploreGraph(candidate, 'citations')}>
          {t('discover.citedBy')}
        </Button>
        <Button size="sm" onClick={() => onExploreGraph(candidate, 'references')}>
          {t('discover.references')}
        </Button>
        <Button size="sm" onClick={() => onExploreGraph(candidate, 'related')}>
          {t('discover.related')}
        </Button>

        {hasAbstract && (
          <Button
            size="sm"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            icon={<ChevronDown className={`size-3.5 transition-transform ${expanded ? 'rotate-180' : ''}`} />}
          >
            {expanded ? t('discover.hideAbstract') : t('discover.showAbstract')}
          </Button>
        )}

        <span className="ml-auto flex items-center gap-3 pl-2 text-xs text-ink-3">
          <span data-tip={pdfHint} className="inline-flex items-center gap-1.5">
            {PDF_ICON[candidate.pdf_status]}
            {pdfLabel}
          </span>
          {externalUrl && (
            <a
              href={externalUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex h-7 items-center gap-1 rounded-md px-1.5 transition-colors hover:bg-hover hover:text-ink"
            >
              {t('discover.openSource')}
              <ExternalLink className="size-3" />
            </a>
          )}
        </span>
      </div>
    </article>
  );
};
