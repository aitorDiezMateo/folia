import type { Paper } from '../types/folia';

export type CitationFormat = 'bibtex' | 'apa' | 'ieee' | 'chicago' | 'csl';

function makeCiteKey(paper: Paper): string {
  if (paper.csl_json && typeof paper.csl_json.id === 'string' && paper.csl_json.id) {
    return paper.csl_json.id;
  }
  const first = (paper.authors[0] || 'paper').split(/\s+/).pop()?.toLowerCase().replace(/[^a-z]/g, '') || 'paper';
  const year = paper.year ?? 'nd';
  const word = (paper.title.match(/[A-Za-z]{4,}/)?.[0] || 'ref').toLowerCase();
  return `${first}${year}${word}`;
}

function formatAuthorsAPA(authors: string[]): string {
  if (!authors.length) return 'Unknown Author';
  const formatted = authors.map((name) => {
    const parts = name.trim().split(/\s+/);
    if (parts.length === 1) return parts[0];
    const family = parts[parts.length - 1];
    const initials = parts
      .slice(0, -1)
      .map((p) => `${p[0]?.toUpperCase() || ''}.`)
      .join(' ');
    return `${family}, ${initials}`;
  });
  if (formatted.length === 1) return formatted[0];
  if (formatted.length === 2) return `${formatted[0]}, & ${formatted[1]}`;
  return `${formatted.slice(0, -1).join(', ')}, & ${formatted[formatted.length - 1]}`;
}

function formatAuthorsIEEE(authors: string[]): string {
  if (!authors.length) return 'Unknown Author';
  const formatted = authors.map((name) => {
    const parts = name.trim().split(/\s+/);
    if (parts.length === 1) return parts[0];
    const family = parts[parts.length - 1];
    const initials = parts
      .slice(0, -1)
      .map((p) => `${p[0]?.toUpperCase() || ''}.`)
      .join(' ');
    return `${initials} ${family}`;
  });
  if (formatted.length === 1) return formatted[0];
  if (formatted.length === 2) return `${formatted[0]} and ${formatted[1]}`;
  return `${formatted.slice(0, -1).join(', ')}, and ${formatted[formatted.length - 1]}`;
}

export function formatCitation(paper: Paper, format: CitationFormat): string {
  const key = makeCiteKey(paper);
  const year = paper.year ? String(paper.year) : 'n.d.';
  const venue = paper.venue || (paper.arxiv_id ? `arXiv:${paper.arxiv_id}` : '');

  switch (format) {
    case 'bibtex': {
      const entryType = venue.toLowerCase().includes('proc') || venue.toLowerCase().includes('conf')
        ? 'inproceedings'
        : 'article';
      const lines = [
        `@${entryType}{${key},`,
        `  title = {${paper.title}},`,
        `  author = {${paper.authors.length ? paper.authors.join(' and ') : 'Unknown'}},`,
      ];
      if (paper.year) lines.push(`  year = {${paper.year}},`);
      if (venue) lines.push(`  ${entryType === 'inproceedings' ? 'booktitle' : 'journal'} = {${venue}},`);
      if (paper.doi) lines.push(`  doi = {${paper.doi}},`);
      if (paper.arxiv_id) {
        lines.push(`  eprint = {${paper.arxiv_id}},`);
        lines.push(`  archivePrefix = {arXiv},`);
      }
      lines.push('}');
      return lines.join('\n');
    }
    case 'apa': {
      const doiPart = paper.doi ? ` https://doi.org/${paper.doi}` : '';
      const venuePart = venue ? ` *${venue}*.` : '';
      return `${formatAuthorsAPA(paper.authors)} (${year}). ${paper.title}.${venuePart}${doiPart}`.trim();
    }
    case 'ieee': {
      const venuePart = venue ? `, *${venue}*` : '';
      const doiPart = paper.doi ? `, doi: ${paper.doi}` : '';
      return `${formatAuthorsIEEE(paper.authors)}, "${paper.title}"${venuePart}, ${year}${doiPart}.`;
    }
    case 'chicago': {
      const authors = paper.authors.length ? paper.authors.join(', ') : 'Unknown Author';
      const venuePart = venue ? ` *${venue}*` : '';
      const doiPart = paper.doi ? ` https://doi.org/${paper.doi}.` : '.';
      return `${authors}. "${paper.title}."${venuePart} (${year})${doiPart}`;
    }
    case 'csl':
      return JSON.stringify(paper.csl_json || { id: key, title: paper.title }, null, 2);
  }
}

export function formatMultipleBibTeX(papers: Paper[]): string {
  return papers.map((p) => formatCitation(p, 'bibtex')).join('\n\n') + (papers.length ? '\n' : '');
}
