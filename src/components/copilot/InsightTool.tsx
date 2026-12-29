import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, Check, Pin } from 'lucide-react';
import { api } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { LanguageCode, Paper } from '../../types/folia';
import { MarkdownRenderer } from '../common/MarkdownRenderer';
import { Button, IconButton, SkeletonLines } from '../common/ui';

export interface ToolRequest {
  kind: 'equation' | 'table';
  input: string;
}

const stripDelimiters = (latex: string) => latex.replace(/^\s*\$+|\$+\s*$/g, '').trim();

/** Equation breakdown and table/figure explainer. Takes over the rail while open, one tool at a time. */
export const InsightTool: React.FC<{
  request: ToolRequest;
  paper: Paper;
  lang: LanguageCode;
  onBack: () => void;
  onBlocksChanged: () => Promise<void>;
}> = ({ request, paper, lang, onBack, onBlocksChanged }) => {
  const { t } = useTranslation();
  const visualCrop = useFoliaStore((s) => s.visualCrop);
  const notify = useFoliaStore((s) => s.notify);
  const [input, setInput] = useState(request.input);
  const [result, setResult] = useState<Record<string, any> | null>(null);
  const [status, setStatus] = useState<'idle' | 'loading' | 'error'>('idle');
  const [pinned, setPinned] = useState(false);
  const seq = useRef(0);
  const isEquation = request.kind === 'equation';

  const run = useCallback(
    async (text: string) => {
      const mine = ++seq.current;
      setStatus('loading');
      setPinned(false);
      try {
        const common = { image_base64: visualCrop?.imageBase64, language: lang };
        const res = isEquation
          ? await api.equationBreakdown(paper.id, { equation_text: text || visualCrop?.text || '', ...common })
          : await api.tableFigureExplain(paper.id, { snippet: text || visualCrop?.text || '', ...common });
        if (mine !== seq.current) return;
        setResult(res.result);
        setStatus('idle');
      } catch {
        if (mine === seq.current) setStatus('error');
      }
    },
    [isEquation, paper.id, lang, visualCrop]
  );

  // Coming from a PDF selection, the intent is already clear: start right away.
  useEffect(() => {
    setInput(request.input);
    setResult(null);
    setStatus('idle');
    if (request.input) void run(request.input);
    return () => {
      seq.current += 1;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request]);

  // Pin exactly what is on screen instead of asking the model for a second version.
  const pin = async () => {
    if (!result) return;
    try {
      await api.createBlock(paper.id, {
        section_id: useFoliaStore.getState().activeSectionKey,
        block_type: isEquation ? 'equation_breakdown' : 'table_figure',
        language: lang,
        content: result,
      });
      setPinned(true);
      await onBlocksChanged();
    } catch {
      notify(t('app.requestFailed'), 'error');
    }
  };

  const canRun = Boolean(input.trim() || visualCrop);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-9 shrink-0 items-center gap-1 px-2">
        <IconButton label={t('copilot.backToChat')} onClick={onBack}>
          <ArrowLeft className="size-4" />
        </IconButton>
        <h2 className="text-[13px] font-medium">{isEquation ? t('reader.breakdownEq') : t('reader.translateTable')}</h2>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6 pt-1">
        <textarea
          autoFocus={!request.input}
          rows={2}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && canRun) {
              e.preventDefault();
              void run(input.trim());
            }
          }}
          placeholder={isEquation ? t('copilot.equationPlaceholder') : t('copilot.tablePlaceholder')}
          aria-label={isEquation ? t('copilot.equationPlaceholder') : t('copilot.tablePlaceholder')}
          className={`field-sizing-content block max-h-44 w-full resize-none border-b border-line-strong bg-transparent pb-2 leading-relaxed focus:border-accent ${
            isEquation ? 'font-mono text-xs' : 'text-[13px]'
          }`}
        />
        {visualCrop && (
          <img src={visualCrop.imageBase64} alt={t('copilot.scopes.visual_crop')} className="mt-3 max-h-32 rounded" />
        )}
        <div className="mt-3 flex items-center gap-2">
          <Button
            variant="primary"
            className="h-7"
            busy={status === 'loading'}
            disabled={!canRun}
            onClick={() => void run(input.trim())}
          >
            {t('copilot.explain')}
          </Button>
          {result && status !== 'loading' && (
            <Button
              className="h-7"
              disabled={pinned}
              icon={pinned ? <Check className="size-3.5 text-ok" /> : <Pin className="size-3.5" />}
              onClick={() => void pin()}
            >
              {pinned ? t('copilot.pinned') : t('copilot.pinToPaper')}
            </Button>
          )}
        </div>

        {status === 'error' && <p className="mt-5 text-[13px] text-ink-2">{t('copilot.toolFailed')}</p>}
        {status === 'loading' && <SkeletonLines lines={5} className="mt-6" />}

        {result && status !== 'loading' && isEquation && (
          <div className="fade-up mt-5 text-[13px]">
            {result.latex && <MarkdownRenderer className="chat-prose" content={`$$\n${stripDelimiters(result.latex)}\n$$`} />}
            <MarkdownRenderer className="chat-prose mt-3" content={result.intuitive_summary || ''} />
            {Array.isArray(result.terms) && result.terms.length > 0 && (
              <dl className="mt-4">
                {result.terms.map((tm: any, i: number) => (
                  <div key={i} className="flex gap-4 border-t border-line py-2">
                    <dt className="w-20 shrink-0">
                      <MarkdownRenderer className="chat-prose" content={`$${stripDelimiters(String(tm.symbol))}$`} />
                    </dt>
                    <dd className="min-w-0 leading-relaxed">
                      {tm.meaning}
                      {tm.role && <span className="text-ink-3"> · {tm.role}</span>}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
            {result.toy_example && (
              <>
                <h3 className="mb-1.5 mt-5 font-medium">{t('copilot.workedExample')}</h3>
                <MarkdownRenderer className="chat-prose" content={result.toy_example} />
              </>
            )}
            {result.pytorch_code && (
              <>
                <h3 className="mb-1.5 mt-5 font-medium">PyTorch</h3>
                <MarkdownRenderer className="chat-prose" content={`\`\`\`python\n${result.pytorch_code}\n\`\`\``} />
              </>
            )}
          </div>
        )}

        {result && status !== 'loading' && !isEquation && (
          <div className="fade-up mt-5">
            <h3 className="mb-2 text-sm font-semibold leading-snug">{result.title}</h3>
            <MarkdownRenderer
              className="chat-prose"
              content={(result.bullets || []).map((b: string) => `- ${b}`).join('\n')}
            />
          </div>
        )}
      </div>
    </div>
  );
};
