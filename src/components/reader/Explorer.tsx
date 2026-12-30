import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Highlighter, Layers, ListTree, Sigma } from 'lucide-react';
import { plainText, SKIM_LAYERS } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { Highlight, NotationEntry, PaperSection, SkimmingLayers } from '../../types/folia';
import { ConfirmDelete, SkeletonLines } from '../common/ui';

type ExplorerTab = 'outline' | 'highlights' | 'skimming' | 'glossary';

interface ExplorerProps {
  sections: PaperSection[];
  highlights: Highlight[];
  glossary: NotationEntry[] | null;
  skimming: SkimmingLayers | null;
  skimmingFailed: boolean;
  enabledSkim: Record<string, boolean>;
  onNeedSkimming: () => void;
  onToggleSkim: (key: string) => void;
  onSelectSection: (sec: PaperSection) => void;
  onDeleteHighlight: (id: string) => void;
}

const Empty: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <p className="px-2.5 py-2 text-[13px] leading-relaxed text-ink-3">{children}</p>
);

const PageNo: React.FC<{ page: number }> = ({ page }) => (
  <span className="shrink-0 text-xs tabular-nums text-ink-3">{page}</span>
);

export const Explorer: React.FC<ExplorerProps> = ({
  sections,
  highlights,
  glossary,
  skimming,
  skimmingFailed,
  enabledSkim,
  onNeedSkimming,
  onToggleSkim,
  onSelectSection,
  onDeleteHighlight,
}) => {
  const { t } = useTranslation();
  const activeSectionKey = useFoliaStore((s) => s.activeSectionKey);
  const jumpToPdfPage = useFoliaStore((s) => s.jumpToPdfPage);
  const [tab, setTab] = useState<ExplorerTab>('outline');

  const tabs: Array<{ id: ExplorerTab; label: string; icon: React.ReactNode }> = [
    { id: 'outline', label: t('reader.outline'), icon: <ListTree className="size-4" /> },
    { id: 'highlights', label: t('reader.highlights'), icon: <Highlighter className="size-4" /> },
    { id: 'skimming', label: t('reader.skimming'), icon: <Layers className="size-4" /> },
    { id: 'glossary', label: t('reader.glossary'), icon: <Sigma className="size-4" /> },
  ];

  const sortedHighlights = [...highlights].sort((a, b) => a.page_number - b.page_number);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div role="group" aria-label={t('reader.explorer')} className="flex shrink-0 gap-0.5 px-2 pt-2">
        {tabs.map((tb) => (
          <button
            key={tb.id}
            type="button"
            aria-pressed={tab === tb.id}
            aria-label={tb.label}
            data-tip={tb.label}
            onClick={() => {
              setTab(tb.id);
              if (tb.id === 'skimming') onNeedSkimming();
            }}
            className={`flex h-7 flex-1 items-center justify-center rounded-md transition-colors ${
              tab === tb.id ? 'bg-active text-ink' : 'text-ink-3 hover:bg-hover hover:text-ink'
            }`}
          >
            {tb.icon}
          </button>
        ))}
      </div>
      <h2 className="shrink-0 px-4.5 pb-1 pt-3 text-xs font-medium text-ink-3">{tabs.find((tb) => tb.id === tab)?.label}</h2>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {tab === 'outline' &&
          (sections.length ? (
            sections.map((sec) => (
              <button
                key={sec.id}
                type="button"
                aria-current={activeSectionKey === sec.section_key || undefined}
                data-tip={sec.title.length > 26 ? sec.title : undefined}
                onClick={() => onSelectSection(sec)}
                style={{ paddingLeft: 10 + Math.max(0, sec.level - 1) * 12 }}
                className={`flex w-full items-baseline gap-2 rounded-md py-1 pr-2.5 text-left text-[13px] leading-snug ${
                  activeSectionKey === sec.section_key ? 'bg-active font-medium text-ink' : 'text-ink-2 hover:bg-hover'
                }`}
              >
                <span className="min-w-0 flex-1 truncate">{sec.title}</span>
                <PageNo page={sec.page_start} />
              </button>
            ))
          ) : (
            <Empty>{t('reader.noSections')}</Empty>
          ))}

        {tab === 'highlights' &&
          (sortedHighlights.length ? (
            sortedHighlights.map((hl) => (
              <div key={hl.id} className="group relative rounded-md hover:bg-hover">
                <button
                  type="button"
                  onClick={() => jumpToPdfPage(hl.page_number)}
                  className="flex w-full gap-2.5 px-2.5 py-2 text-left text-[13px] leading-snug"
                >
                  <span
                    aria-hidden
                    className="mt-1 size-2.5 shrink-0 rounded-[3px]"
                    style={{ backgroundColor: hl.color }}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="line-clamp-3 text-ink-2">{hl.text}</span>
                    {hl.note && <span className="mt-1 block text-ink">{hl.note}</span>}
                  </span>
                  <span className="transition-opacity group-has-[.reveal:focus-within]:opacity-0 group-hover:opacity-0">
                    <PageNo page={hl.page_number} />
                  </span>
                </button>
                <span className="reveal absolute right-1 top-1.5">
                  <ConfirmDelete
                    label={t('reader.deleteHighlight')}
                    confirmLabel={t('library.confirmDelete')}
                    className="size-6"
                    onConfirm={() => onDeleteHighlight(hl.id)}
                  />
                </span>
              </div>
            ))
          ) : (
            <Empty>{t('reader.noHighlights')}</Empty>
          ))}

        {tab === 'skimming' &&
          (skimming ? (
            SKIM_LAYERS.map(({ key, color }) => {
              const items = skimming[key] || [];
              const on = Boolean(enabledSkim[key]);
              return (
                <div key={key}>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={on}
                    disabled={!items.length}
                    onClick={() => onToggleSkim(key)}
                    className="flex h-7 w-full items-center gap-2.5 rounded-md px-2.5 text-left text-[13px] hover:enabled:bg-hover disabled:opacity-45"
                  >
                    <span
                      className="size-2.5 rounded-full border-[1.5px]"
                      style={{ borderColor: color, backgroundColor: on ? color : 'transparent' }}
                    />
                    <span className={`flex-1 ${on ? 'font-medium' : 'text-ink-2'}`}>
                      {t(`reader.skimmingTypes.${key}`)}
                    </span>
                    <span className="text-xs tabular-nums text-ink-3">{items.length}</span>
                  </button>
                  {on &&
                    items.map((item, i) => (
                      <button
                        key={i}
                        type="button"
                        onClick={() => jumpToPdfPage(item.page_number)}
                        className="flex w-full gap-2 rounded-md py-1.5 pl-[30px] pr-2.5 text-left text-[13px] leading-snug text-ink-2 hover:bg-hover"
                      >
                        <span className="line-clamp-4 min-w-0 flex-1">{plainText(item.text)}</span>
                        <PageNo page={item.page_number} />
                      </button>
                    ))}
                </div>
              );
            })
          ) : skimmingFailed ? (
            <Empty>{t('reader.skimmingFailed')}</Empty>
          ) : (
            <SkeletonLines lines={5} className="px-2.5 py-2" />
          ))}

        {tab === 'glossary' &&
          (glossary === null ? (
            <SkeletonLines lines={5} className="px-2.5 py-2" />
          ) : glossary.length ? (
            glossary.map((g, i) => (
              <button
                key={`${g.symbol}-${i}`}
                type="button"
                onClick={() => jumpToPdfPage(g.page_number)}
                className="block w-full rounded-md px-2.5 py-2 text-left text-[13px] leading-snug hover:bg-hover"
              >
                <span className="flex items-baseline gap-2">
                  <span className="shrink-0 font-mono text-xs font-medium text-accent">{g.symbol}</span>
                  <span className="min-w-0 flex-1 truncate font-medium">{g.name}</span>
                  <PageNo page={g.page_number} />
                </span>
                <span className="mt-0.5 block text-ink-2">{g.definition}</span>
              </button>
            ))
          ) : (
            <Empty>{t('reader.noGlossary')}</Empty>
          ))}
      </div>
    </div>
  );
};
