import React from 'react';
import { useTranslation } from 'react-i18next';
import { Download } from 'lucide-react';
import { fileSlug, saveFile } from '../../services/download';
import { useFoliaStore } from '../../stores/useFoliaStore';
import { Button, MenuItem, Popover } from '../common/ui';

type Format = 'markdown' | 'csv';

/** Saves a log or a table as text to read or as data for a spreadsheet. */
export const ExportMenu: React.FC<{ name: string; load: (format: Format) => Promise<string> }> = ({ name, load }) => {
  const { t } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const save = async (format: Format) => {
    try {
      const text = await load(format);
      // The mark makes Excel read the accents of a CSV as UTF-8.
      if (format === 'csv') saveFile(`${fileSlug(name, 'folia')}.csv`, `\uFEFF${text}`, 'text/csv');
      else saveFile(`${fileSlug(name, 'folia')}.md`, text, 'text/markdown');
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };
  return (
    <Popover
      align="right"
      trigger={({ toggle, open }) => (
        <Button
          size="sm"
          variant="outline"
          icon={<Download className="size-3.5" />}
          aria-expanded={open}
          onClick={toggle}
        >
          {t('tables.export')}
        </Button>
      )}
    >
      {(close) =>
        (['markdown', 'csv'] as const).map((format) => (
          <MenuItem
            key={format}
            hint={format === 'markdown' ? '.md' : '.csv'}
            onClick={() => {
              close();
              void save(format);
            }}
          >
            {t(`tables.formats.${format}`)}
          </MenuItem>
        ))
      }
    </Popover>
  );
};
