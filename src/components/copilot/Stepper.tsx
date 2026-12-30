import React, { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Pause, Play, SkipBack, SkipForward } from 'lucide-react';
import { IconButton } from '../common/ui';
import type { Player, StepText } from './stepPlayer';

/** `inline` drops the bar chrome so the stepper sits quietly under a visual in running text. */
export const Stepper: React.FC<{ player: Player; steps: StepText[]; inline?: boolean }> = ({ player, steps, inline }) => {
  const { t } = useTranslation();
  const { index, count, playing, go, toggle } = player;
  const textRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    textRef.current?.scrollTo({ top: 0 });
  }, [index]);

  return (
    <div
      className={
        inline
          ? 'flex max-h-[190px] gap-3.5 pt-3'
          : 'flex max-h-[168px] shrink-0 gap-5 border-t border-line bg-canvas px-5 py-3.5'
      }
    >
      <div className="flex shrink-0 items-center self-start">
        <IconButton label={t('studio.prev')} disabled={index === 0} onClick={() => go(index - 1)}>
          <SkipBack className="size-4" />
        </IconButton>
        <button
          type="button"
          aria-label={playing ? t('studio.pause') : t('studio.play')}
          data-tip={playing ? t('studio.pause') : t('studio.play')}
          onClick={toggle}
          className="press mx-1 flex size-8 items-center justify-center rounded-md bg-accent-solid text-white transition-[filter,transform] hover:brightness-110"
        >
          {playing ? <Pause className="size-3.5 fill-current" /> : <Play className="ml-0.5 size-3.5 fill-current" />}
        </button>
        <IconButton label={t('studio.next')} disabled={index >= count - 1} onClick={() => go(index + 1)}>
          <SkipForward className="size-4" />
        </IconButton>
      </div>
      {/* Every step shares one grid cell, so the bar is as tall as its longest step and the canvas never jumps. */}
      <div ref={textRef} className="grid min-h-0 min-w-0 flex-1 overflow-y-auto pr-1" aria-live="polite">
        {steps.map((step, i) => (
          <div key={i} className={`[grid-area:1/1] ${i === index ? '' : 'invisible'}`} aria-hidden={i !== index}>
            <div className="flex items-baseline justify-between gap-4 pt-1">
              <p className="text-sm font-semibold leading-snug">
                <span className="mr-2 font-normal tabular-nums text-ink-3">
                  {i + 1} / {count}
                </span>
                {step.title}
              </p>
              {step.action}
            </div>
            <p className="mt-1 max-w-[92ch] text-[13.5px] leading-[1.6] text-ink-2">{step.body}</p>
          </div>
        ))}
      </div>
    </div>
  );
};
