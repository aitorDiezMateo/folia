import React from 'react';
import { useTranslation } from 'react-i18next';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type {
  AlgorithmSpecData,
  AlgorithmTraceData,
  ArchitectureFlowData,
  CustomLabData,
  LanguageCode,
  Paper,
  PrerequisiteGraphData,
  ReviewerAuditData,
  StudioArtifactKind,
  TableChartData,
} from '../../types/folia';
import { MarkdownRenderer } from '../common/MarkdownRenderer';
import { AlgorithmView } from './AlgorithmView';
import { ArchitectureView } from './ArchitectureView';
import { PrereqView } from './PrereqView';
import { ResultChart } from './ResultChart';
import { ReviewerAudit } from './ReviewerAudit';

export interface ArtifactBodyProps {
  kind: StudioArtifactKind;
  data: Record<string, any>;
  lang: LanguageCode;
  /** Sits in running text, where the host shows the title and the page scrolls. */
  inline?: boolean;
  paper?: Pick<Paper, 'id' | 'title'>;
  /** Left out when the visual spans several papers. */
  onJumpToPage?: (page: number) => void;
  onExplore?: (prompt: string) => void;
  canAsk?: boolean;
}

const nowhere = () => {};

/** Model-written HTML runs in an opaque origin: it can script itself, but never reach the app. */
const LabFrame: React.FC<{ lab: CustomLabData; className: string }> = ({ lab, className }) => {
  const isDark = useFoliaStore((s) => s.isDark);
  return (
    <iframe
      title={lab.title}
      sandbox="allow-scripts"
      srcDoc={lab.html_code}
      style={{ colorScheme: isDark ? 'dark' : 'light' }}
      className={`w-full rounded-lg border border-line ${className}`}
    />
  );
};

/** Draws any Studio visual, full-screen in the Studio or inline beside text. */
export const ArtifactBody: React.FC<ArtifactBodyProps> = ({
  kind,
  data,
  lang,
  inline,
  paper,
  onJumpToPage,
  onExplore,
  canAsk,
}) => {
  const { t } = useTranslation();
  switch (kind) {
    case 'architecture':
      return (
        <ArchitectureView
          data={data as ArchitectureFlowData}
          lang={lang}
          inline={inline}
          onJumpToPage={onJumpToPage}
          onExplore={onExplore}
          canAsk={canAsk}
        />
      );
    case 'algorithm':
      return <AlgorithmView data={data as AlgorithmTraceData} lang={lang} inline={inline} />;
    case 'algorithm_spec': {
      const spec = data as AlgorithmSpecData;
      const md = [
        spec.summary && spec.summary,
        spec.problem_formulation && `### ${t('studio.spec.problem')}\n\n${spec.problem_formulation}`,
        spec.equations?.length
          ? `### ${t('studio.spec.equations')}\n\n${spec.equations
              .map((eq) => `- ${eq.latex}${eq.meaning ? `: ${eq.meaning}` : ''}`)
              .join('\n')}`
          : '',
        spec.hyperparameters?.length
          ? `### ${t('studio.spec.hyperparameters')}\n\n| ${t('studio.spec.parameter')} | ${t('studio.spec.value')} | ${t('studio.spec.note')} |\n|---|---|---|\n${spec.hyperparameters
              .map((h) => `| \`${h.name}\` | \`${h.value}\` | ${h.source_note || h.range || ''} |`)
              .join('\n')}`
          : '',
        spec.pseudocode_steps?.length
          ? `### ${t('studio.spec.steps')}\n\n${spec.pseudocode_steps
              .map((s) => `${s.step}. **${s.title}**: ${s.detail}`)
              .join('\n')}`
          : '',
        spec.python_skeleton && `### ${t('studio.spec.skeleton')}\n\n\`\`\`python\n${spec.python_skeleton}\n\`\`\``,
        spec.validation_tests?.length
          ? `### ${t('studio.spec.checks')}\n\n${spec.validation_tests.map((v) => `- ${v}`).join('\n')}`
          : '',
      ]
        .filter(Boolean)
        .join('\n\n');
      const rendered = (
        <MarkdownRenderer
          content={md}
          className="chat-prose max-w-[76ch]"
          onCitationClick={onJumpToPage}
        />
      );
      return inline ? (
        rendered
      ) : (
        <div className="mx-auto max-w-4xl px-5 pb-16 pt-7 @2xl:px-8 @4xl:px-12">
          <h2 className="mb-4 text-lg font-semibold leading-snug">{spec.algorithm_name}</h2>
          {rendered}
        </div>
      );
    }
    case 'prereq':
      return <PrereqView data={data as PrerequisiteGraphData} paper={paper} lang={lang} inline={inline} />;
    case 'reviewer2': {
      const audit = <ReviewerAudit audit={data as ReviewerAuditData} onJumpToPage={onJumpToPage || nowhere} />;
      return (
        <div
          role="region"
          aria-label={t('studio.reviewer2')}
          tabIndex={0}
          className={inline ? 'max-h-[560px] overflow-y-auto' : 'h-full overflow-y-auto'}
        >
          {audit}
        </div>
      );
    }
    case 'table_chart': {
      const chart = data as TableChartData;
      if (inline) {
        return (
          <>
            {chart.insight && (
              <MarkdownRenderer
                content={chart.insight}
                className="chat-prose mb-5 !text-[13.5px] !leading-[1.6] !text-ink-2"
                onCitationClick={onJumpToPage}
              />
            )}
            <ResultChart chart={chart} />
          </>
        );
      }
      return (
        <div className="mx-auto max-w-5xl px-5 pb-16 pt-7 @2xl:px-8 @4xl:px-12">
          <h2 className="text-lg font-semibold leading-snug">{chart.title}</h2>
          {chart.insight && (
            <MarkdownRenderer
              content={chart.insight}
              className="chat-prose mb-7 mt-1.5 max-w-[72ch] text-ink-2"
              onCitationClick={onJumpToPage}
            />
          )}
          <ResultChart chart={chart} />
        </div>
      );
    }
    case 'micro_sim':
    case 'custom_lab': {
      const lab = data as CustomLabData;
      const tall = kind === 'custom_lab';
      if (inline) {
        return (
          <>
            {lab.description && <p className="mb-4 text-[13.5px] leading-[1.6] text-ink-2">{lab.description}</p>}
            <LabFrame lab={lab} className={`block ${tall ? 'h-[520px]' : 'h-[420px]'}`} />
          </>
        );
      }
      return (
        <div
          className={`mx-auto flex h-full max-w-6xl flex-col px-5 pb-6 pt-7 @2xl:px-8 @4xl:px-12 ${tall ? 'min-h-[560px]' : 'min-h-[460px]'}`}
        >
          <h2 className="text-lg font-semibold leading-snug">{lab.title}</h2>
          {lab.description && (
            <p className="mt-1.5 max-w-[72ch] text-sm leading-relaxed text-ink-2">{lab.description}</p>
          )}
          <LabFrame lab={lab} className="mt-5 min-h-0 flex-1" />
        </div>
      );
    }
    default:
      return null;
  }
};
