import React from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUpRight, PinOff } from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { LanguageCode, LivingBlock, Paper, StudioArtifactKind } from '../../types/folia';
import { ErrorBoundary } from '../common/ErrorBoundary';
import { Button, ConfirmDelete } from '../common/ui';
import { ArtifactBody } from './ArtifactBody';

/** A saved Studio artifact, live beside the section it was pinned to. */
export const PinnedArtifact: React.FC<{
  block: LivingBlock;
  paper: Paper;
  lang: LanguageCode;
  onUnpin: () => void;
  onJumpToPage: (page: number) => void;
}> = ({ block, paper, lang, onUnpin, onJumpToPage }) => {
  const { t } = useTranslation();
  const openStudioArtifact = useFoliaStore((s) => s.openStudioArtifact);
  const { content } = block;
  const kind = content.kind as StudioArtifactKind;
  const data: Record<string, any> | undefined = content.data;
  const version = Number(content.version ?? content.current_version) || 0;
  const failed = <p className="text-[13px] text-ink-2">{t('visual.failed')}</p>;

  return (
    <figure className="@container my-9 border-y border-line py-5 font-sans">
      <figcaption className="mb-4 flex items-start justify-between gap-4">
        <div className="min-w-0">
          <span className="text-xs font-medium text-accent">{t(`studio.kinds.${kind}`)}</span>
          <div className="mt-0.5 text-balance text-[15px] font-semibold leading-snug">
            {content.title || data?.title}
            {version > 0 && <span className="ml-2 text-xs font-normal tabular-nums text-ink-3">v{version}</span>}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {content.artifact_id && (
            <Button variant="link" className="h-7 text-xs" onClick={() => openStudioArtifact(content.artifact_id)}>
              {t('visual.openInStudio')} <ArrowUpRight className="size-3.5" />
            </Button>
          )}
          <ConfirmDelete
            label={t('studio.unpin')}
            confirmLabel={t('studio.confirmUnpin')}
            icon={<PinOff className="size-3.5" />}
            onConfirm={onUnpin}
          />
        </div>
      </figcaption>
      {data ? (
        <ErrorBoundary fallback={failed} resetKey={data}>
          <ArtifactBody inline kind={kind} data={data} lang={lang} paper={paper} onJumpToPage={onJumpToPage} />
        </ErrorBoundary>
      ) : (
        failed
      )}
    </figure>
  );
};
