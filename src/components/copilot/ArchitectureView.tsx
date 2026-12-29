import React, { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowRight, FlaskConical, Sparkles, X } from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { ArchitectureFlowData, LanguageCode } from '../../types/folia';
import { Button, IconButton } from '../common/ui';
import { FlowCanvas, type FlowNode } from './FlowCanvas';
import { Stepper } from './Stepper';
import { usePlayer } from './stepPlayer';

/** Fills its container in the Studio; `inline` gives it a fixed height for running text. */
export const ArchitectureView: React.FC<{
  data: ArchitectureFlowData;
  lang: LanguageCode;
  /** Left out when the diagram spans several papers and a page number would be ambiguous. */
  onJumpToPage?: (page: number) => void;
  /** Where "Explore in Studio" sends its prompt; by default, the lab of the open paper. */
  onExplore?: (prompt: string) => void;
  /** False where no Copilot is on screen. */
  canAsk?: boolean;
  inline?: boolean;
}> = ({ data, lang, onJumpToPage, onExplore, canAsk = true, inline }) => {
  const { t } = useTranslation();
  const triggerCopilotAction = useFoliaStore((s) => s.triggerCopilotAction);
  const launchStudioLab = useFoliaStore((s) => s.launchStudioLab);
  const steps = useMemo(() => data.steps || [], [data.steps]);
  const player = usePlayer(steps.length, 3200);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const step = steps[player.index];

  useEffect(() => {
    setSelectedId(null);
  }, [data]);

  const selectedNode = useMemo(
    () => (selectedId ? data.nodes.find((n) => n.id === selectedId) || null : null),
    [data.nodes, selectedId]
  );

  const selectedDetail = useMemo(() => {
    if (!selectedNode) return null;
    const nodeById = new Map(data.nodes.map((n) => [n.id, n]));
    const relatedSteps = steps.filter((s) => s.active_node_ids?.includes(selectedNode.id));
    const incoming = (data.edges || [])
      .filter((e) => e.target === selectedNode.id)
      .map((e) => nodeById.get(e.source)?.label)
      .filter(Boolean) as string[];
    const outgoing = (data.edges || [])
      .filter((e) => e.source === selectedNode.id)
      .map((e) => nodeById.get(e.target)?.label)
      .filter(Boolean) as string[];
    const edgeIds = (data.edges || [])
      .filter((e) => e.source === selectedNode.id || e.target === selectedNode.id)
      .map((e) => e.id);
    const body =
      selectedNode.explanation ||
      relatedSteps.map((s) => s.explanation).filter(Boolean).join(' ') ||
      selectedNode.sublabel ||
      '';
    return { relatedSteps, incoming, outgoing, edgeIds, body };
  }, [selectedNode, data.nodes, data.edges, steps]);

  const nodes = useMemo<FlowNode[]>(
    () =>
      data.nodes.map((n) => ({
        id: n.id,
        label: n.label,
        sublabel: n.sublabel,
        mono: n.tensor_shape,
        clickable: true,
        title: t('studio.clickToInspect'),
      })),
    [data, t]
  );

  const askAboutNode = (node: ArchitectureFlowData['nodes'][number]) => {
    const prompt =
      lang === 'es'
        ? `Explica en detalle el bloque «${node.label}»${node.sublabel ? ` (${node.sublabel})` : ''} de la arquitectura del paper: qué recibe, qué calcula exactamente y por qué es importante.`
        : `Explain the "${node.label}"${node.sublabel ? ` (${node.sublabel})` : ''} block in this paper's architecture: what it takes in, what it computes, and why it matters.`;
    triggerCopilotAction(prompt, 'ask');
  };

  const exploreNode = (node: ArchitectureFlowData['nodes'][number]) => {
    const name = `${node.label}${node.sublabel ? ` (${node.sublabel})` : ''}`;
    const inputs = selectedDetail?.incoming.join(', ');
    const outputs = selectedDetail?.outgoing.join(', ');
    const prompt =
      lang === 'es'
        ? [
            `Crea un laboratorio interactivo centrado solo en el bloque «${name}» de «${data.title}».`,
            'Muestra su subdiagrama interno, un ejemplo numérico pequeño con entradas editables y controles para sus parámetros clave, y actualiza la salida en vivo.',
            node.tensor_shape && `Respeta la forma de sus tensores: ${node.tensor_shape}.`,
            inputs && `Recibe datos de: ${inputs}.`,
            outputs && `Envía su salida a: ${outputs}.`,
          ]
        : [
            `Build an interactive lab focused only on the "${name}" block of "${data.title}".`,
            'Show its internal sub-diagram, a small numerical example with editable inputs, and controls for its key parameters, updating the output live.',
            node.tensor_shape && `Keep its tensor shapes: ${node.tensor_shape}.`,
            inputs && `It takes input from: ${inputs}.`,
            outputs && `It sends its output to: ${outputs}.`,
          ];
    const text = prompt.filter(Boolean).join(' ');
    if (onExplore) onExplore(text);
    else launchStudioLab({ kind: 'custom_lab', prompt: text, autoRun: true });
  };

  return (
    <div className={inline ? '' : 'flex h-full min-h-0 flex-col'}>
      <div className={inline ? 'h-[340px]' : 'min-h-0 flex-1'}>
        <FlowCanvas
          embedded={inline}
          label={data.title}
          nodes={nodes}
          edges={data.edges || []}
          activeNodeIds={selectedNode ? [selectedNode.id] : step?.active_node_ids}
          activeEdgeIds={selectedDetail ? selectedDetail.edgeIds : step?.active_edge_ids}
          onNodeClick={(id) => {
            setSelectedId((prev) => (prev === id ? null : id));
            const idx = steps.findIndex((s) => s.active_node_ids?.includes(id));
            if (idx >= 0) player.go(idx);
          }}
          onPaneClick={() => setSelectedId(null)}
        />
      </div>
      {selectedNode && selectedDetail ? (
        <div className={inline ? 'pt-3' : 'shrink-0 border-t border-line bg-canvas px-6 py-4'} aria-live="polite">
          <div className={`flex items-start justify-between gap-4 ${inline ? 'flex-col gap-y-2 @xl:flex-row' : ''}`}>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline gap-2.5">
                <h3 className="text-sm font-semibold text-ink">{selectedNode.label}</h3>
                {selectedNode.sublabel && <span className="text-xs text-ink-2">{selectedNode.sublabel}</span>}
                {selectedNode.tensor_shape && (
                  <code className="rounded bg-accent-soft px-1.5 py-0.5 font-mono text-[11.5px] text-accent">
                    {selectedNode.tensor_shape}
                  </code>
                )}
              </div>
              {selectedDetail.body && (
                <p className="mt-1.5 max-w-[92ch] text-[13.5px] leading-[1.6] text-ink-2">{selectedDetail.body}</p>
              )}
              {(selectedDetail.incoming.length > 0 || selectedDetail.outgoing.length > 0) && (
                <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-3">
                  {selectedDetail.incoming.length > 0 && (
                    <span>
                      {t('studio.inputsFrom')}: <span className="text-ink-2">{selectedDetail.incoming.join(', ')}</span>
                    </span>
                  )}
                  {selectedDetail.outgoing.length > 0 && (
                    <span>
                      {t('studio.sendsTo')}: <span className="text-ink-2">{selectedDetail.outgoing.join(', ')}</span>
                    </span>
                  )}
                </div>
              )}
            </div>
            <div className="flex shrink-0 flex-wrap items-center justify-end gap-x-3.5 gap-y-1">
              {onJumpToPage && selectedNode.page_number && (
                <Button variant="link" onClick={() => onJumpToPage(selectedNode.page_number!)}>
                  {t('reader.goToPageN', { page: selectedNode.page_number })} <ArrowRight className="size-3.5" />
                </Button>
              )}
              <Button variant="link" onClick={() => exploreNode(selectedNode)}>
                <FlaskConical className="size-3.5" /> {t('studio.explore')}
              </Button>
              {canAsk && (
                <Button variant="link" onClick={() => askAboutNode(selectedNode)}>
                  <Sparkles className="size-3.5" /> {t('studio.askCopilot')}
                </Button>
              )}
              <IconButton label={t('studio.closeInspector')} onClick={() => setSelectedId(null)}>
                <X className="size-4" />
              </IconButton>
            </div>
          </div>
        </div>
      ) : (
        step && (
          <Stepper
            inline={inline}
            player={player}
            steps={steps.map((s) => ({
              title: s.title,
              body: s.explanation,
              action: onJumpToPage && s.page_number ? (
                <Button variant="link" onClick={() => onJumpToPage(s.page_number!)}>
                  {t('reader.goToPageN', { page: s.page_number })} <ArrowRight className="size-3.5" />
                </Button>
              ) : undefined,
            }))}
          />
        )
      )}
    </div>
  );
};
