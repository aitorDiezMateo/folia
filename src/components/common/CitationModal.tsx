import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Copy, Download } from 'lucide-react';
import { formatCitation, type CitationFormat } from '../../services/citation';
import { useFoliaStore } from '../../stores/useFoliaStore';
import { Button, Modal, Segmented } from './ui';

const FORMATS: Array<{ id: CitationFormat; label: string }> = [
  { id: 'bibtex', label: 'BibTeX' },
  { id: 'apa', label: 'APA 7' },
  { id: 'ieee', label: 'IEEE' },
  { id: 'chicago', label: 'Chicago' },
  { id: 'csl', label: 'CSL-JSON' },
];

export const CitationModal: React.FC = () => {
  const { t } = useTranslation();
  const { citationPaper, setCitationPaper, notify } = useFoliaStore();
  const [format, setFormat] = useState<CitationFormat>('bibtex');
  const [copied, setCopied] = useState(false);

  if (!citationPaper) return null;

  const output = formatCitation(citationPaper, format);
  const isProse = format !== 'bibtex' && format !== 'csl';

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(output);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      notify(t('app.copyFailed'), 'error');
    }
  };

  const handleDownload = () => {
    const ext = format === 'bibtex' ? 'bib' : format === 'csl' ? 'json' : 'txt';
    const url = URL.createObjectURL(new Blob([output], { type: 'text/plain;charset=utf-8' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `${citationPaper.csl_json?.id || 'citation'}.${ext}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <Modal
      title={citationPaper.title}
      subtitle={[citationPaper.authors.join(', '), citationPaper.year].filter(Boolean).join(' · ')}
      closeLabel={t('app.close')}
      onClose={() => setCitationPaper(null)}
      footer={
        <>
          <Button icon={<Download className="size-3.5" />} onClick={handleDownload}>
            {t('app.download')}
          </Button>
          <Button
            variant="primary"
            icon={copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
            onClick={() => void handleCopy()}
          >
            {copied ? t('app.copied') : t('app.copy')}
          </Button>
        </>
      }
    >
      <div className="min-h-0 space-y-4 overflow-y-auto px-5 pb-5 pt-1">
        <Segmented label={t('library.cite')} value={format} options={FORMATS} onChange={setFormat} />
        <pre
          tabIndex={0}
          className={`max-h-72 overflow-y-auto whitespace-pre-wrap break-words rounded-lg bg-rail p-4 leading-relaxed ${
            isProse ? 'font-sans text-sm' : 'font-mono text-[12.5px]'
          }`}
        >
          {output}
        </pre>
      </div>
    </Modal>
  );
};
