import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ExternalLink, X } from 'lucide-react';
import { api } from '../../services/api';
import { findIdentifier } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { InlineCitationCardData } from '../../types/folia';
import { Button, IconButton, SkeletonLines } from '../common/ui';

export interface CitationLookup {
  refNumber?: number;
  /** Bibliography entry when known, otherwise the selected text. */
  raw?: string;
}

export const CitationCard: React.FC<{ paperId: string; lookup: CitationLookup; onClose: () => void }> = ({
  paperId,
  lookup,
  onClose,
}) => {
  const { t } = useTranslation();
  const { openPaperTab, importByIdentifier } = useFoliaStore();
  const [card, setCard] = useState<InlineCitationCardData | null>(null);
  const [failed, setFailed] = useState(false);
  const { refNumber, raw } = lookup;

  useEffect(() => {
    let live = true;
    setCard(null);
    setFailed(false);
    api
      .lookupCitationCard(paperId, { ref_number: refNumber, query: raw })
      .then((res) => live && setCard(res))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [paperId, refNumber, raw]);

  const title = card?.found !== false && card?.title ? card.title : '';
  const entry = raw || card?.raw_reference || '';
  const authors = (card?.authors || []).slice(0, 3).join(', ') + ((card?.authors?.length || 0) > 3 ? ' et al.' : '');
  const published = [card?.year, card?.venue].filter(Boolean).join(' · ');
  const identifier = card && !card.in_workspace ? findIdentifier(`${card.url || ''} ${entry}`) : null;

  return (
    <div className="p-3.5">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1 text-[13px] leading-snug">
          {refNumber != null && <span className="mr-1.5 tabular-nums text-ink-3">[{refNumber}]</span>}
          {title ? (
            <span className="font-semibold">{title}</span>
          ) : (
            <span className="line-clamp-4 leading-relaxed text-ink-2">{entry}</span>
          )}
        </div>
        <IconButton label={t('app.close')} className="-mr-1 -mt-1 size-6" onClick={onClose}>
          <X className="size-3.5" />
        </IconButton>
      </div>

      {!card && !failed && <SkeletonLines lines={2} className="mt-3" />}
      {(failed || (card && !title)) && <p className="mt-2 text-xs text-ink-3">{t('reader.citationFailed')}</p>}
      {card && (
        <>
          {title && (authors || published) && (
            <p className="mt-1 text-xs leading-relaxed text-ink-2">
              {authors}
              {published && <span className="block text-ink-3">{published}</span>}
            </p>
          )}
          {title && card.tldr && <p className="mt-2 line-clamp-5 text-[13px] leading-relaxed text-ink-2">{card.tldr}</p>}
          <div className="mt-3 flex items-center gap-4 text-[13px] empty:hidden">
            {card.in_workspace && card.local_paper_id && (
              <Button variant="link" onClick={() => openPaperTab(card.local_paper_id!)}>
                {t('reader.openInTab')}
              </Button>
            )}
            {identifier && (
              <Button
                variant="link"
                onClick={() => {
                  void importByIdentifier(identifier);
                  onClose();
                }}
              >
                {t('reader.addToLibrary')}
              </Button>
            )}
            {card.url && (
              <a
                href={card.url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-ink-2 hover:text-ink"
              >
                {t('reader.openSource')} <ExternalLink className="size-3" />
              </a>
            )}
          </div>
        </>
      )}
    </div>
  );
};
