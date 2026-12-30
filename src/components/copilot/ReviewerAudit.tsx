import React from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Check, CircleSlash } from 'lucide-react';
import type { ReviewerAuditData } from '../../types/folia';
import { MarkdownRenderer } from '../common/MarkdownRenderer';
import { PageChip } from '../common/ui';

const Alignment: React.FC<{ value: string }> = ({ value }) => {
  const { t } = useTranslation();
  const key = /over/i.test(value) ? 'overstated' : /^support/i.test(value) ? 'supported' : 'partial';
  const look = {
    supported: { icon: <Check className="size-3.5" />, tone: 'text-ok' },
    partial: { icon: <AlertTriangle className="size-3.5" />, tone: 'text-warn' },
    overstated: { icon: <CircleSlash className="size-3.5" />, tone: 'text-bad' },
  }[key];
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap text-[13px] font-medium ${look.tone}`}>
      {look.icon}
      {t(`studio.alignment.${key}`)}
    </span>
  );
};

const COLUMNS = '@4xl:grid-cols-[1.15fr_1.15fr_112px_1.25fr]';

export const ReviewerAudit: React.FC<{ audit: ReviewerAuditData; onJumpToPage: (page: number) => void }> = ({
  audit,
  onJumpToPage,
}) => {
  const { t } = useTranslation();
  const claims = audit.claim_vs_evidence || [];
  const lists = [
    { title: t('studio.hiddenLimitations'), items: audit.hidden_limitations },
    { title: t('studio.reproGaps'), items: audit.reproducibility_gaps },
    { title: t('studio.authorQuestions'), items: audit.questions_for_authors },
  ];

  return (
    <article className="mx-auto max-w-6xl px-5 pb-20 pt-7 @2xl:px-8 @4xl:px-12">
      <section className="max-w-[76ch] rounded-lg bg-warn/8 px-5 py-4">
        <h2 className="mb-1.5 text-[13px] font-medium text-warn">{t('studio.verdict')}</h2>
        <MarkdownRenderer content={audit.overall_verdict} className="font-serif-read" onCitationClick={onJumpToPage} />
      </section>

      {claims.length > 0 && (
        <section className="mt-12">
          <h2 className="text-base font-semibold">{t('studio.claimVsEvidence')}</h2>
          <div role="table" aria-label={t('studio.claimVsEvidence')} className="mt-3 text-sm leading-relaxed">
            <div
              role="row"
              className={`hidden gap-7 border-b border-line-strong pb-2 text-[13px] text-ink-3 @4xl:grid ${COLUMNS}`}
            >
              {(['claim', 'evidence', 'alignmentLabel', 'critique'] as const).map((c) => (
                <span key={c} role="columnheader">
                  {t(`studio.${c}`)}
                </span>
              ))}
            </div>
            {claims.map((c, i) => (
              <div
                key={i}
                role="row"
                className={`grid gap-x-7 gap-y-2 border-b border-line py-5 last:border-0 ${COLUMNS}`}
              >
                <p role="cell" className="font-medium">
                  {c.claim}
                </p>
                <p role="cell" className="text-ink-2">
                  {c.evidence}{' '}
                  {Boolean(c.page_number) && (
                    <PageChip onClick={() => onJumpToPage(c.page_number!)}>
                      {t('reader.pageN', { page: c.page_number })}
                    </PageChip>
                  )}
                </p>
                <div role="cell">
                  <Alignment value={c.alignment || ''} />
                </div>
                <p role="cell" className="text-ink-2">
                  {c.critique}
                </p>
              </div>
            ))}
          </div>
        </section>
      )}

      <div className="mt-12 grid gap-x-10 gap-y-10 @3xl:grid-cols-3">
        {lists.map(({ title, items }) =>
          items?.length ? (
            <section key={title}>
              <h2 className="border-b border-line pb-2 text-sm font-semibold">{title}</h2>
              <ul className="text-sm leading-relaxed text-ink-2">
                {items.map((item, i) => (
                  <li key={i} className="border-b border-line py-3 last:border-0">
                    {item}
                  </li>
                ))}
              </ul>
            </section>
          ) : null
        )}
      </div>
    </article>
  );
};
