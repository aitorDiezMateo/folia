import React from 'react';
import { useTranslation } from 'react-i18next';
import { formatAgo, parseTimestamp } from '../../services/usage';

/** How long ago something happened, with the exact time in its tooltip. */
export const When: React.FC<{ value: string }> = ({ value }) => {
  const { i18n } = useTranslation();
  const ms = parseTimestamp(value);
  if (ms == null) return null;
  return (
    <time dateTime={new Date(ms).toISOString()} data-tip={new Date(ms).toLocaleString(i18n.language)}>
      {formatAgo(ms, i18n.language)}
    </time>
  );
};
