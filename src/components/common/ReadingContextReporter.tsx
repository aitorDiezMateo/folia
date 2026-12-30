import { useEffect, useState } from 'react';
import { api } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';

const SETTLE_MS = 600;
const MAX_SELECTION = 6000;

/** Text selected inside the paper. A selection in the Copilot or in a menu says nothing about the paper. */
function selectedInPaper(): string {
  const selection = document.getSelection();
  const node = selection?.anchorNode;
  const element = node instanceof Element ? node : node?.parentElement;
  return element?.closest('main') ? String(selection).trim().slice(0, MAX_SELECTION) : '';
}

/**
 * Tells the local service what is on screen, so that a connected agent can be asked about "this paragraph".
 * Nothing leaves the computer from here, and nothing is sent when the reader has turned sharing off.
 */
export const ReadingContextReporter: React.FC = () => {
  const paperId = useFoliaStore((s) => s.activeTabId);
  const projectId = useFoliaStore((s) => (s.activeTabId ? s.allPapersById[s.activeTabId]?.project_id : undefined));
  const page = useFoliaStore((s) => s.activePdfPage);
  const section = useFoliaStore((s) => s.activeSectionKey);
  const view = useFoliaStore((s) => s.viewMode);
  const settingsLoaded = useFoliaStore((s) => Object.keys(s.settings).length > 0);
  const shares = useFoliaStore((s) => s.settings.agent_security?.share_reading_context ?? true);
  const [selection, setSelection] = useState('');

  useEffect(() => {
    if (!shares || !paperId) return;
    let timer = 0;
    const onChange = () => {
      clearTimeout(timer);
      timer = window.setTimeout(() => setSelection(selectedInPaper()), SETTLE_MS / 2);
    };
    document.addEventListener('selectionchange', onChange);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('selectionchange', onChange);
      setSelection('');
    };
  }, [shares, paperId]);

  const active = settingsLoaded && shares ? paperId : null;

  // An empty report clears the last one: no paper is open, or sharing was just turned off.
  useEffect(() => {
    if (settingsLoaded && !active) void api.reportReading({}).catch(() => {});
  }, [settingsLoaded, active]);

  useEffect(() => {
    if (!active) return;
    const timer = setTimeout(() => {
      void api
        .reportReading({
          paper_id: active,
          project_id: projectId,
          page,
          section_key: section.slice(0, 300),
          selected_text: selection,
          view,
        })
        .catch(() => {});
    }, SETTLE_MS);
    return () => clearTimeout(timer);
  }, [active, projectId, page, section, selection, view]);

  return null;
};
