import React, { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FlaskConical, Sparkles, X } from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { AlgorithmTraceData, LanguageCode } from '../../types/folia';
import { Button, IconButton } from '../common/ui';
import { Stepper } from './Stepper';
import { show, usePlayer } from './stepPlayer';

/** Fills its container in the Studio; `inline` lets it flow in running text, where the host shows the title. */
export const AlgorithmView: React.FC<{ data: AlgorithmTraceData; lang: LanguageCode; inline?: boolean }> = ({
  data,
  lang,
  inline,
}) => {
  const { t } = useTranslation();
  const triggerCopilotAction = useFoliaStore((s) => s.triggerCopilotAction);
  const launchStudioLab = useFoliaStore((s) => s.launchStudioLab);
  const player = usePlayer(data.iterations.length, 2400);
  const [inspectedLine, setInspectedLine] = useState<number | null>(null);
  const [selectedVar, setSelectedVar] = useState<string | null>(null);
  const current = data.iterations[player.index];
  const previous = data.iterations[player.index - 1];

  useEffect(() => {
    setInspectedLine(null);
    setSelectedVar(null);
  }, [data]);

  const lineToSteps = useMemo(() => {
    const map = new Map<number, number[]>();
    data.iterations.forEach((it, idx) => {
      const list = map.get(it.active_line) || [];
      list.push(idx);
      map.set(it.active_line, list);
    });
    return map;
  }, [data.iterations]);

  const handleLineClick = (lineNum: number) => {
    const matching = lineToSteps.get(lineNum) || [];
    if (matching.length > 0) {
      setInspectedLine(null);
      const currentPos = matching.indexOf(player.index);
      const nextIdx = currentPos >= 0 ? matching[(currentPos + 1) % matching.length] : matching[0];
      player.go(nextIdx);
    } else {
      setInspectedLine((prev) => (prev === lineNum ? null : lineNum));
    }
  };

  const askAboutLine = (lineNum: number, lineText: string) => {
    const clean = lineText.replace(/^\s*\d+:\s?/, '');
    const prompt =
      lang === 'es'
        ? `Explica en detalle el paso ${lineNum} del algoritmo «${data.title}»: \`${clean}\`. ¿Qué calcula exactamente, por qué es clave y cómo se conecta con el resto del método?`
        : `Explain line ${lineNum} of "${data.title}": \`${clean}\`. What does it compute, why is it essential, and how does it connect to the rest of the method?`;
    triggerCopilotAction(prompt, 'ask');
  };

  const experimentWithLine = (lineNum: number, lineText: string) => {
    const clean = lineText.replace(/^\s*\d+:\s?/, '');
    const prompt =
      lang === 'es'
        ? `Crea un laboratorio interactivo para experimentar con la línea ${lineNum} del algoritmo «${data.title}»: \`${clean}\`. Permite editar la entrada (por defecto: ${data.toy_input}) y los parámetros que intervienen en ese paso, ejecútalo paso a paso con reproducción y muestra cómo cambian las variables antes y después.`
        : `Build an interactive playground for line ${lineNum} of "${data.title}": \`${clean}\`. Let me edit the input (default: ${data.toy_input}) and the parameters this step depends on, play it step by step, and show how each variable changes before and after.`;
    launchStudioLab({ kind: 'custom_lab', prompt, autoRun: true });
  };

  const lineActions = (lineNum: number, lineText: string) => (
    <span className="flex shrink-0 items-center gap-3.5">
      <Button variant="link" onClick={() => experimentWithLine(lineNum, lineText)}>
        <FlaskConical className="size-3.5" /> {t('studio.experiment')}
      </Button>
      <Button variant="link" onClick={() => askAboutLine(lineNum, lineText)}>
        <Sparkles className="size-3.5" /> {t('studio.askCopilot')}
      </Button>
    </span>
  );

  const askAboutVariable = (name: string) => {
    const prompt =
      lang === 'es'
        ? `¿Qué representa la variable \`${name}\` en el algoritmo «${data.title}» y cómo evoluciona durante la ejecución?`
        : `What does the variable \`${name}\` represent in "${data.title}", and how does it evolve during execution?`;
    triggerCopilotAction(prompt, 'ask');
  };

  const inspectedText = inspectedLine ? (data.pseudocode_lines[inspectedLine - 1] || '').replace(/^\s*\d+:\s?/, '') : '';
  const inspectedExplanation = inspectedLine
    ? data.line_explanations?.[String(inspectedLine)] || t('studio.noDirectStep')
    : '';

  return (
    <div className={inline ? '' : 'flex h-full min-h-0 flex-col'}>
      <div className={inline ? '' : 'min-h-0 flex-1 overflow-y-auto'}>
        <div className={inline ? 'pb-2' : 'mx-auto max-w-6xl px-5 py-7 @2xl:px-8 @4xl:px-12'}>
          {!inline && <h2 className="text-lg font-semibold leading-snug">{data.title}</h2>}
          <p className="mt-1.5 text-sm text-ink-2">
            {t('studio.toyInput')} <code className="font-mono text-[13px] text-ink">{data.toy_input}</code>
          </p>
          <p className="mt-1 text-xs text-ink-3">{t('studio.clickLineHint')}</p>
          <div
            className={
              inline
                ? 'mt-4 grid gap-x-8 gap-y-5 @xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]'
                : 'mt-6 grid gap-x-12 gap-y-8 @3xl:grid-cols-[1.4fr_1fr]'
            }
          >
            <ol className="space-y-0.5 font-mono text-[13px] leading-relaxed">
              {data.pseudocode_lines.map((line, i) => {
                const lineNum = i + 1;
                const active = inspectedLine ? inspectedLine === lineNum : current?.active_line === lineNum;
                const matching = lineToSteps.get(lineNum) || [];
                const cleanLine = line.replace(/^\s*\d+:\s?/, '');
                return (
                  <li key={i} aria-current={active || undefined}>
                    <button
                      type="button"
                      onClick={() => handleLineClick(lineNum)}
                      data-tip={t('studio.clickToInspect')}
                      className={`group flex w-full cursor-pointer items-baseline gap-4 rounded px-3 py-1.5 text-left transition-colors ${
                        active
                          ? 'bg-accent-soft text-ink ring-1 ring-accent/40'
                          : 'text-ink-2 hover:bg-hover hover:text-ink'
                      }`}
                    >
                      <span className={`w-4 shrink-0 select-none text-right ${active ? 'font-semibold text-accent' : 'text-ink-3'}`}>
                        {lineNum}
                      </span>
                      <span className="min-w-0 flex-1 whitespace-pre-wrap">{cleanLine}</span>
                      {matching.length > 0 && (
                        <span
                          className={`shrink-0 font-sans text-[11px] tabular-nums ${
                            active ? 'text-accent' : 'reveal text-ink-3'
                          }`}
                        >
                          {matching.length === 1
                            ? t('studio.iteration', { step: data.iterations[matching[0]].step })
                            : matching.map((idx) => `#${data.iterations[idx].step}`).join(', ')}
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ol>
            <div>
              <h3 className="border-b border-line-strong pb-2 text-[13px] font-medium text-ink-2">{t('studio.variables')}</h3>
              <ul className="font-mono text-[13px]">
                {Object.entries(current?.variables || {}).map(([name, value]) => {
                  const changed = previous && show(previous.variables?.[name]) !== show(value);
                  const open = selectedVar === name;
                  const history = open
                    ? data.iterations
                        .filter((it) => it.variables && name in it.variables)
                        .map((it) => ({ step: it.step, val: show(it.variables[name]) }))
                    : [];
                  return (
                    <li key={name} className="border-b border-line last:border-0">
                      <button
                        type="button"
                        onClick={() => setSelectedVar((prev) => (prev === name ? null : name))}
                        aria-expanded={open}
                        data-tip={t('studio.clickToInspect')}
                        className="flex w-full cursor-pointer justify-between gap-6 rounded-sm px-1.5 py-2 text-left transition-colors hover:bg-hover"
                      >
                        <span className="text-ink-2">{name}</span>
                        <span className={`break-all text-right ${changed ? 'font-medium text-accent' : ''}`}>
                          {show(value)}
                        </span>
                      </button>
                      {open && (
                        <div className="fade-in mb-2.5 mt-0.5 rounded-md bg-rail px-3 py-2 font-sans text-xs text-ink-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium">{t('studio.stepHistory')}</span>
                            <Button
                              variant="link"
                              size="sm"
                              icon={<Sparkles className="size-3" />}
                              onClick={() => askAboutVariable(name)}
                            >
                              {t('studio.askCopilot')}
                            </Button>
                          </div>
                          <ul className="mt-1.5 space-y-1 font-mono text-[12px]">
                            {history.map((h) => (
                              <li key={h.step} className="flex justify-between gap-4">
                                <span className="text-ink-3">{t('studio.iteration', { step: h.step })}</span>
                                <span className="break-all text-right text-ink">{h.val}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>
        </div>
      </div>
      {inspectedLine ? (
        <div className={inline ? 'pt-3' : 'shrink-0 border-t border-line bg-canvas px-6 py-4'} aria-live="polite">
          <div className={`flex items-start justify-between gap-4 ${inline ? 'flex-col gap-y-2 @xl:flex-row' : ''}`}>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline gap-2.5">
                <h3 className="text-sm font-semibold text-ink">{t('studio.lineN', { line: inspectedLine })}</h3>
                <code className="truncate font-mono text-xs text-accent">{inspectedText}</code>
              </div>
              <p className="mt-1.5 max-w-[92ch] text-[13.5px] leading-[1.6] text-ink-2">{inspectedExplanation}</p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {lineActions(inspectedLine, inspectedText)}
              <IconButton label={t('studio.closeInspector')} onClick={() => setInspectedLine(null)}>
                <X className="size-4" />
              </IconButton>
            </div>
          </div>
        </div>
      ) : (
        current && (
          <Stepper
            inline={inline}
            player={player}
            steps={data.iterations.map((it) => {
              const lineText = data.pseudocode_lines[it.active_line - 1] || '';
              return {
                title: `${t('studio.iteration', { step: it.step })} · ${t('studio.lineN', { line: it.active_line })}`,
                body: it.explanation,
                action: lineActions(it.active_line, lineText),
              };
            })}
          />
        )
      )}
    </div>
  );
};
