import React from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUpRight, RefreshCw } from 'lucide-react';
import { isLocalOutput } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { LanguageCode, VisualPlanSlot } from '../../types/folia';
import { ErrorBoundary } from '../common/ErrorBoundary';
import { Button, IconButton, SkeletonLines } from '../common/ui';
import type { VisualEntry } from '../reader/useVisualPlan';
import { ArtifactBody } from './ArtifactBody';

interface InlineVisualCardProps {
  slot: VisualPlanSlot;
  entry: VisualEntry;
  lang: LanguageCode;
  /** `force` redraws a visual that already exists. */
  onRequest: (force: boolean) => void;
  onJumpToPage: (page: number) => void;
}

/** A Studio visual set beside the text it explains. */
export const InlineVisualCard: React.FC<InlineVisualCardProps> = ({ slot, entry, lang, onRequest, onJumpToPage }) => {
  const { t } = useTranslation();
  const openStudio = useFoliaStore((s) => s.openStudio);
  const { status, data } = entry;
  const loading = status === 'loading';
  const failed = (
    <p className="text-[13px] text-ink-2">
      {t('visual.failed')}{' '}
      <Button variant="link" disabled={loading} onClick={() => onRequest(Boolean(data))}>
        {t('visual.retry')}
      </Button>
    </p>
  );

  return (
    <figure className="@container my-9 border-y border-line py-5 font-sans" aria-busy={loading}>
      <figcaption className="mb-4 flex items-start justify-between gap-4">
        <div className="min-w-0">
          <span className="text-xs font-medium text-accent">{t(`visual.kinds.${slot.kind}`)}</span>
          <div className="mt-0.5 text-balance text-[15px] font-semibold leading-snug">{data?.title || slot.label}</div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {data && (
            <IconButton label={t('visual.refresh')} disabled={loading} onClick={() => onRequest(true)}>
              <RefreshCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} />
            </IconButton>
          )}
          <Button
            variant="link"
            className="h-7 text-xs"
            onClick={() =>
              openStudio(slot.kind, {
                topic: slot.kind === 'micro_sim' ? slot.topic || '' : undefined,
                autoload: Boolean(data),
              })
            }
          >
            {t('visual.openInStudio')} <ArrowUpRight className="size-3.5" />
          </Button>
        </div>
      </figcaption>

      {data ? (
        <>
          <div className={loading ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
            <ErrorBoundary fallback={failed} resetKey={data}>
              <ArtifactBody inline kind={slot.kind} data={data} lang={lang} onJumpToPage={onJumpToPage} />
            </ErrorBoundary>
          </div>
          {status === 'error' && <p className="mt-3 text-xs text-ink-3">{t('visual.refreshFailed')}</p>}
          {isLocalOutput(data.generated_by) && <p className="mt-3 text-xs text-ink-3">{t('studio.withoutAi')}</p>}
        </>
      ) : loading ? (
        <div role="status">
          <p className="mb-4 text-[13px] text-ink-3">{t(`studio.loading.${slot.kind}`)}</p>
          <SkeletonLines lines={5} />
        </div>
      ) : status === 'error' ? (
        failed
      ) : (
        <Button variant="link" onClick={() => onRequest(false)}>
          {t('visual.generate')}
        </Button>
      )}
    </figure>
  );
};
