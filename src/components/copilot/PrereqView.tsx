import React, { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowRight, Sparkles, X } from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { LanguageCode, Paper, PrerequisiteGraphData } from '../../types/folia';
import { Button, IconButton } from '../common/ui';
import { FlowCanvas, type FlowNode } from './FlowCanvas';

/** Fills its container in the Studio; `inline` gives it a fixed height for running text. */
export const PrereqView: React.FC<{
  data: PrerequisiteGraphData;
  /** The paper the graph leads to. */
  paper?: Pick<Paper, 'id' | 'title'>;
  lang: LanguageCode;
  inline?: boolean;
}> = ({ data, paper, lang, inline }) => {
  const { t } = useTranslation();
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const triggerCopilotAction = useFoliaStore((s) => s.triggerCopilotAction);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    setSelectedId(null);
  }, [data]);

  const selectedNode = useMemo(
    () => (selectedId ? data.nodes.find((n) => n.id === selectedId) || null : null),
    [data.nodes, selectedId]
  );

  const selectedDetail = useMemo(() => {
    if (!selectedNode) return null;
    const byId = new Map(data.nodes.map((n) => [n.id, n]));
    const incoming = (data.edges || [])
      .filter((e) => e.target === selectedNode.id)
      .map((e) => byId.get(e.source)?.label)
      .filter(Boolean) as string[];
    const outgoing = (data.edges || [])
      .filter((e) => e.source === selectedNode.id)
      .map((e) => byId.get(e.target)?.label)
      .filter(Boolean) as string[];
    const edgeIds = (data.edges || [])
      .filter((e) => e.source === selectedNode.id || e.target === selectedNode.id)
      .map((e) => e.id);
    const inLibrary = Boolean(selectedNode.local_paper_id && selectedNode.local_paper_id !== paper?.id);
    return { incoming, outgoing, edgeIds, inLibrary };
  }, [selectedNode, data.nodes, data.edges, paper?.id]);

  const nodes = useMemo<FlowNode[]>(
    () =>
      data.nodes.map((n) => ({
        id: n.id,
        label: n.label,
        sublabel: n.mastery_hint,
        emphasis: n.id === 'target',
        done: Boolean(n.is_read),
        clickable: true,
        title: t('studio.clickToInspect'),
      })),
    [data, t]
  );

  const target = paper?.title || '';
  const askAboutPrereq = (node: PrerequisiteGraphData['nodes'][number]) => {
    const prompt =
      lang === 'es'
        ? `Explica el concepto previo «${node.label}» y por qué es necesario para entender «${target}».`
        : `Explain the prerequisite "${node.label}" and how it connects to "${target}".`;
    triggerCopilotAction(prompt, 'ask');
  };

  return (
    <div className={inline ? '' : 'flex h-full min-h-0 flex-col'}>
      <div className={inline ? 'h-[340px]' : 'min-h-0 flex-1'}>
        <FlowCanvas
          embedded={inline}
          label={t('studio.prereq')}
          nodes={nodes}
          edges={(data.edges || []).map((e) => ({ id: e.id, source: e.source, target: e.target, label: e.relation }))}
          activeNodeIds={selectedNode ? [selectedNode.id] : undefined}
          activeEdgeIds={selectedDetail?.edgeIds}
          onNodeClick={(id) => setSelectedId((prev) => (prev === id ? null : id))}
          onPaneClick={() => setSelectedId(null)}
        />
      </div>
      {selectedNode && selectedDetail ? (
        <div className={inline ? 'pt-3' : 'shrink-0 border-t border-line bg-canvas px-6 py-4'} aria-live="polite">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline gap-2.5">
                <h3 className="text-sm font-semibold text-ink">{selectedNode.label}</h3>
                {selectedNode.type && (
                  <span className="rounded bg-elevated px-1.5 py-0.5 text-[11px] capitalize text-ink-3">
                    {selectedNode.type}
                  </span>
                )}
              </div>
              {selectedNode.mastery_hint && (
                <p className="mt-1.5 max-w-[92ch] text-[13.5px] leading-[1.6] text-ink-2">{selectedNode.mastery_hint}</p>
              )}
              {(selectedDetail.incoming.length > 0 || selectedDetail.outgoing.length > 0) && (
                <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-3">
                  {selectedDetail.incoming.length > 0 && (
                    <span>
                      {t('studio.buildsOn')}: <span className="text-ink-2">{selectedDetail.incoming.join(', ')}</span>
                    </span>
                  )}
                  {selectedDetail.outgoing.length > 0 && (
                    <span>
                      {t('studio.enables')}: <span className="text-ink-2">{selectedDetail.outgoing.join(', ')}</span>
                    </span>
                  )}
                </div>
              )}
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {selectedDetail.inLibrary && selectedNode.local_paper_id && (
                <Button variant="link" onClick={() => openPaperTab(selectedNode.local_paper_id!)}>
                  {t('reader.openInTab')} <ArrowRight className="size-3.5" />
                </Button>
              )}
              <Button variant="link" onClick={() => askAboutPrereq(selectedNode)}>
                <Sparkles className="size-3.5" /> {t('studio.askCopilot')}
              </Button>
              <IconButton label={t('studio.closeInspector')} onClick={() => setSelectedId(null)}>
                <X className="size-4" />
              </IconButton>
            </div>
          </div>
        </div>
      ) : (
        <p className={`text-[13px] text-ink-2 ${inline ? 'pt-3' : 'shrink-0 border-t border-line px-6 py-3'}`}>
          {t('studio.prereqLegend')}
        </p>
      )}
    </div>
  );
};
