import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUp, Wand2 } from 'lucide-react';
import { suggestedRefinements } from '../../services/studio';
import type { StudioArtifactKind } from '../../types/folia';
import { Spinner } from '../common/ui';

/** One line under every visual: say what to change, get a new version. */
export const RefineBar: React.FC<{
  kind: StudioArtifactKind;
  data: Record<string, any>;
  busy: boolean;
  /** Resolves to false when nothing changed, so the reader's words are kept. */
  onRefine: (instruction: string) => Promise<boolean>;
}> = ({ kind, data, busy, onRefine }) => {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const own = suggestedRefinements(data);
  const chips = own.length ? own : (t(`studio.refineIdeas.${kind}`, { returnObjects: true }) as string[]);

  const submit = async (instruction: string) => {
    if (busy || !instruction.trim()) return;
    if (await onRefine(instruction.trim())) setText('');
  };

  return (
    <form
      aria-busy={busy}
      onSubmit={(e) => {
        e.preventDefault();
        void submit(text);
      }}
      className="flex shrink-0 flex-col border-t border-line bg-canvas px-5 @3xl:h-11 @3xl:flex-row @3xl:items-center @3xl:gap-4"
    >
      <div className="flex h-10 min-w-0 shrink-0 @3xl:flex-1 @3xl:shrink items-center gap-2.5">
        {busy ? <Spinner className="shrink-0 text-accent" /> : <Wand2 className="size-4 shrink-0 text-ink-3" />}
        <input
          value={text}
          disabled={busy}
          maxLength={8000}
          onChange={(e) => setText(e.target.value)}
          placeholder={busy ? t('studio.refining') : t('studio.refinePlaceholder')}
          aria-label={t('studio.refine')}
          className="h-full min-w-0 flex-1 bg-transparent text-[13.5px]"
        />
        {text.trim() && !busy && (
          <button
            type="submit"
            aria-label={t('studio.refine')}
            data-tip={t('studio.refine')}
            data-tip-keys="Enter"
            className="press flex size-7 shrink-0 items-center justify-center rounded-md bg-accent-solid text-white transition-[filter,transform] hover:brightness-110"
          >
            <ArrowUp className="size-3.5" />
          </button>
        )}
      </div>
      {!text && (
        <div className="no-scrollbar flex min-w-0 gap-1 overflow-x-auto pb-2 @3xl:max-w-[56%] @3xl:pb-0">
          {chips.map((chip) => (
            <button
              key={chip}
              type="button"
              disabled={busy}
              data-tip={chip}
              onClick={() => void submit(chip)}
              className="h-7 max-w-60 shrink-0 truncate rounded-md px-2 text-xs text-ink-2 transition-colors hover:enabled:bg-hover hover:enabled:text-ink disabled:opacity-45"
            >
              {chip}
            </button>
          ))}
        </div>
      )}
    </form>
  );
};
