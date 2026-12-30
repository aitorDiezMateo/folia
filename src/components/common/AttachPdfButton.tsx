import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2, Paperclip } from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';

/** File picker that puts a real PDF behind a paper imported as metadata only. */
export const AttachPdfButton: React.FC<{ paperId: string }> = ({ paperId }) => {
  const { t } = useTranslation();
  const attachPdf = useFoliaStore((s) => s.attachPdf);
  const [busy, setBusy] = useState(false);
  return (
    <label className="relative inline-flex shrink-0 items-center gap-1 rounded-sm font-medium text-accent hover:underline has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent">
      {busy ? <Loader2 className="size-3 animate-spin" /> : <Paperclip className="size-3" />}
      {t('library.attachPdf')}
      <input
        type="file"
        accept=".pdf,application/pdf"
        className="sr-only"
        disabled={busy}
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = '';
          if (!file) return;
          setBusy(true);
          void attachPdf(paperId, file).finally(() => setBusy(false));
        }}
      />
    </label>
  );
};
