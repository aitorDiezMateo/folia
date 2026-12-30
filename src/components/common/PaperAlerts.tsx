import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, ExternalLink, FileClock, X } from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { AffectedNote, PaperAlert } from '../../types/folia';
import { Button, IconButton, PageChip } from './ui';

const SHOWN = 3;

/** One note, quote or table cell that leans on the text that changed. */
const Affected: React.FC<{ note: AffectedNote; alert: PaperAlert }> = ({ note, alert }) => {
  const { t } = useTranslation();
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const { page } = note;
  return (
    <li className="py-2">
      <p className="line-clamp-2 max-w-[72ch] text-[13px] leading-relaxed text-ink">{note.quote || note.note}</p>
      <p className="mt-0.5 text-xs text-ink-2">
        {t(`alerts.noteType.${note.type}`)}
        {page != null && (
          <PageChip onClick={() => openPaperTab(alert.paper_id, page)}>{t('reader.pageN', { page })}</PageChip>
        )}
        {note.change === 'gone' && t('alerts.gone', { version: alert.latest_version })}
        {note.change === 'moved' && t('alerts.moved', { page: note.new_page, version: alert.latest_version })}
      </p>
    </li>
  );
};

const AlertItem: React.FC<{ alert: PaperAlert; showTitle: boolean }> = ({ alert, showTitle }) => {
  const { t } = useTranslation();
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const dismissAlert = useFoliaStore((s) => s.dismissAlert);
  const [open, setOpen] = useState(false);
  const notes = alert.affected || [];
  const total = alert.affected_total ?? notes.length;
  const newVersion = alert.kind === 'new_version';

  const effect = newVersion
    ? alert.compared === false
      ? t('alerts.notCompared')
      : total
        ? t('alerts.changed', { count: total })
        : t('alerts.nothingChanged')
    : total
      ? t('alerts.leansOnIt', { count: total })
      : '';

  return (
    <li className="flex items-start gap-3 py-3">
      {newVersion ? (
        <FileClock className="mt-0.5 size-4 shrink-0 text-ink-3" aria-hidden />
      ) : (
        <AlertTriangle className={`mt-0.5 size-4 shrink-0 ${alert.serious ? 'text-bad' : 'text-warn'}`} aria-hidden />
      )}
      <div className="min-w-0 flex-1 text-[13px] leading-relaxed">
        <p>
          <span className={`font-medium ${alert.serious ? 'text-bad' : 'text-ink'}`}>
            {t(`alerts.kind.${alert.kind}`, { latest: alert.latest_version, have: alert.have_version })}
          </span>
          {showTitle && (
            <button
              type="button"
              onClick={() => openPaperTab(alert.paper_id)}
              className="block max-w-full truncate text-left text-ink hover:text-accent"
            >
              {alert.paper_title}
            </button>
          )}
        </p>
        <div className="mt-0.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-2">
          {effect && <span>{effect}</span>}
          {notes.length > 0 && (
            <Button variant="link" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>
              {t(open ? 'alerts.hideList' : 'alerts.showList')}
            </Button>
          )}
          {alert.url && (
            <a
              href={alert.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 font-medium text-accent underline-offset-3 hover:underline"
            >
              {t(newVersion ? 'alerts.openVersion' : 'alerts.openNotice')}
              <ExternalLink className="size-3" aria-hidden />
            </a>
          )}
        </div>
        {open && (
          <ul className="fade-up mt-1.5 divide-y divide-line">
            {notes.map((note) => (
              <Affected key={`${note.type}-${note.id}`} note={note} alert={alert} />
            ))}
          </ul>
        )}
      </div>
      <IconButton
        label={t('alerts.dismiss')}
        className="-mr-1 -mt-0.5"
        onClick={() => void dismissAlert(alert.id)}
      >
        <X className="size-3.5" />
      </IconButton>
    </li>
  );
};

/** Retractions, corrections and new versions, with what the reader wrote that they touch. */
export const PaperAlerts: React.FC<{ alerts: PaperAlert[]; showTitle?: boolean; className?: string }> = ({
  alerts,
  showTitle = false,
  className = '',
}) => {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  if (!alerts.length) return null;
  const shown = all ? alerts : alerts.slice(0, SHOWN);
  return (
    <section aria-label={t('alerts.title')} className={`rounded-lg bg-rail px-4 py-1 ${className}`}>
      <ul className="divide-y divide-line">
        {shown.map((alert) => (
          <AlertItem key={alert.id} alert={alert} showTitle={showTitle} />
        ))}
      </ul>
      {alerts.length > SHOWN && (
        <Button variant="link" className="mb-2.5 text-[13px]" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? t('alerts.showFewer') : t('alerts.showAll', { count: alerts.length })}
        </Button>
      )}
    </section>
  );
};
