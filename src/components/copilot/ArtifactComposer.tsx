import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { isBackMatter } from '../../services/paper';
import { COMPOSER_KINDS } from '../../services/studio';
import type {
  PaperFigure,
  PaperSection,
  StudioArtifactKind,
  StudioArtifactScope,
  StudioLaunchDraft,
} from '../../types/folia';
import { FIELD } from '../common/field';
import { Button, IconButton, Kbd } from '../common/ui';
import { Choice } from './ArtifactControls';

export type ComposerRequest = Omit<StudioLaunchDraft, 'token' | 'autoRun' | 'kind'> & { kind: StudioArtifactKind };

const Row: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div className="grid gap-x-6 gap-y-2 border-b border-line py-4 @2xl:grid-cols-[88px_minmax(0,1fr)]">
    <h3 className="pt-1 text-[13px] font-medium text-ink-2">{label}</h3>
    <div className="min-w-0">{children}</div>
  </div>
);

const SELECT = `${FIELD} mt-2.5 max-w-md truncate`;

/** The `+ New` canvas. Mount it with a new `key` to start from another draft. */
export const ArtifactComposer: React.FC<{
  draft: Omit<StudioLaunchDraft, 'token'> | null;
  sections: PaperSection[];
  figures: PaperFigure[];
  /** Section in view, offered first when the reader narrows the focus. */
  activeSectionKey: string;
  onCreate: (request: ComposerRequest) => void;
}> = ({ draft, sections, figures, activeSectionKey, onCreate }) => {
  const { t } = useTranslation();
  const targets = sections.filter((s) => !isBackMatter(s));
  const [kind, setKind] = useState<StudioArtifactKind>(draft?.kind || 'custom_lab');
  const [crop, setCrop] = useState(draft?.crop || null);
  const [scope, setScope] = useState<StudioArtifactScope>(draft?.scope_type || (draft?.crop ? 'crop' : 'paper'));
  const [sectionKey, setSectionKey] = useState(
    draft?.scope_type === 'section' && draft.scope_ref ? draft.scope_ref : activeSectionKey
  );
  const [figureId, setFigureId] = useState((draft?.scope_type === 'figure' && draft.scope_ref) || '');
  const [prompt, setPrompt] = useState(draft?.prompt || '');

  // Sections and figures may still be loading when the composer opens.
  const section = targets.find((s) => s.section_key === sectionKey) || targets[0];
  const figure = figures.find((f) => f.id === figureId) || figures[0];
  const ideas = t(`studio.ideas.${kind}`, { returnObjects: true }) as string[];

  const applyIdea = (idea: string) =>
    setPrompt((current) => {
      const text = current.trim();
      return !text || ideas.includes(text) ? idea : `${text}\n${idea}`;
    });

  const submit = () => {
    const ref =
      scope === 'section'
        ? section?.section_key
        : scope === 'figure'
          ? figure?.id
          : scope === 'crop' && crop
            ? draft?.scope_ref || `p. ${crop.pageNumber}`
            : '';
    onCreate({
      kind,
      prompt: prompt.trim(),
      scope_type: scope,
      scope_ref: ref || '',
      crop: scope === 'crop' && crop ? crop : undefined,
    });
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      className="mx-auto w-full max-w-[54rem] px-5 pb-12 @2xl:px-8 pt-8"
    >
      <h2 className="text-lg font-semibold leading-snug">{t('studio.newArtifact')}</h2>
      <p className="mb-3 mt-1 text-sm text-ink-2">{t('studio.composerHint')}</p>

      <Row label={t('studio.format')}>
        <div className="flex flex-wrap gap-0.5">
          {COMPOSER_KINDS.map((k) => (
            <Choice key={k} selected={kind === k} onClick={() => setKind(k)}>
              {t(`studio.kinds.${k}`)}
            </Choice>
          ))}
        </div>
        <p className="mt-1.5 text-[13px] leading-relaxed text-ink-2">{t(`studio.kindHints.${kind}`)}</p>
      </Row>

      <Row label={t('studio.focus')}>
        <div className="flex flex-wrap gap-0.5">
          <Choice selected={scope === 'paper'} onClick={() => setScope('paper')}>
            {t('copilot.scopes.full_paper')}
          </Choice>
          {targets.length > 0 && (
            <Choice selected={scope === 'section'} onClick={() => setScope('section')}>
              {t('studio.scopeSection')}
            </Choice>
          )}
          {figures.length > 0 && (
            <Choice selected={scope === 'figure'} onClick={() => setScope('figure')}>
              {t('studio.scopeFigure')}
            </Choice>
          )}
          {crop && (
            <Choice selected={scope === 'crop'} onClick={() => setScope('crop')}>
              {t('studio.scopeCrop')}
            </Choice>
          )}
        </div>
        {scope === 'section' && section && (
          <select
            value={section.section_key}
            onChange={(e) => setSectionKey(e.target.value)}
            aria-label={t('studio.scopeSection')}
            className={SELECT}
          >
            {targets.map((s) => (
              <option key={s.id} value={s.section_key}>
                {s.title}
              </option>
            ))}
          </select>
        )}
        {scope === 'figure' && figure && (
          <select
            value={figure.id}
            onChange={(e) => setFigureId(e.target.value)}
            aria-label={t('studio.scopeFigure')}
            className={SELECT}
          >
            {figures.map((f) => (
              <option key={f.id} value={f.id}>
                {[f.label, f.caption.slice(0, 90)].filter(Boolean).join(' · ')}
              </option>
            ))}
          </select>
        )}
        {scope === 'crop' && crop && (
          <div className="mt-3 flex items-start gap-3">
            {crop.imageBase64 ? (
              <img
                src={crop.imageBase64}
                alt={t('studio.scopeCrop')}
                className="max-h-44 max-w-[75%] rounded border border-line bg-white object-contain"
              />
            ) : (
              <p className="line-clamp-5 min-w-0 flex-1 rounded-lg bg-accent-soft px-3 py-2.5 text-[13px] leading-relaxed text-ink-2">
                {crop.text}
              </p>
            )}
            <div className="flex items-center gap-1 text-xs text-ink-3">
              {t('reader.pageN', { page: crop.pageNumber })}
              <IconButton
                label={t('copilot.removeCrop')}
                className="size-6"
                onClick={() => {
                  setCrop(null);
                  setScope('paper');
                }}
              >
                <X className="size-3.5" />
              </IconButton>
            </div>
          </div>
        )}
      </Row>

      <Row label={t('studio.request')}>
        <textarea
          autoFocus
          rows={3}
          maxLength={8000}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder={t('studio.requestPlaceholder')}
          aria-label={t('studio.request')}
          className="field-sizing-content block max-h-72 min-h-24 w-full resize-none rounded-lg border border-line-control/70 bg-elevated px-3 py-2.5 text-[14.5px] leading-relaxed transition-[border-color,box-shadow] focus-ring"
        />
        <div className="-ml-2 mt-2">
          {ideas.map((idea) => (
            <button
              key={idea}
              type="button"
              onClick={() => applyIdea(idea)}
              className="block rounded-md px-2 py-1 text-left text-[13px] leading-snug text-ink-2 transition-colors hover:bg-hover hover:text-ink"
            >
              {idea}
            </button>
          ))}
        </div>
      </Row>

      <div className="mt-5 flex items-center gap-3">
        <Button type="submit" variant="primary">
          {t('studio.createArtifact')}
        </Button>
        <span className="flex items-center gap-1" aria-hidden>
          <Kbd>Ctrl</Kbd>
          <Kbd>Enter</Kbd>
        </span>
      </div>
    </form>
  );
};
