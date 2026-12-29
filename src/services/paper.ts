import type { LanguageCode, Paper, PaperSection, SkimmingLayers } from '../types/folia';

export const SKIM_LAYERS: Array<{ key: keyof SkimmingLayers; color: string }> = [
  { key: 'objective', color: '#2563EB' },
  { key: 'methodology', color: '#7C3AED' },
  { key: 'results', color: '#059669' },
  { key: 'limitations', color: '#D97706' },
];

/** The paper was imported from a DOI/arXiv record and only has a generated one-page stub as its PDF. */
export function isMetadataOnly(paper: Paper): boolean {
  if (paper.tags.includes('metadata-only')) return true;
  if (paper.page_count > 1) return false;
  const abstract = paper.abstract || '';
  return (
    abstract.includes('Imported metadata reference') ||
    (/Authors:/.test(abstract) && /(DOI|arXiv):/.test(abstract))
  );
}

/** Short summary worth showing; stubs echo the title and DOI back as their "summary". */
export function readableSummary(paper: Paper): string {
  const text = (paper.short_summary || paper.abstract || '').trim();
  if (isMetadataOnly(paper) && text.startsWith(paper.title.slice(0, 40))) return '';
  return text;
}

/** Extracted passages keep Markdown and HTML marks that only add noise in a short excerpt. */
export const plainText = (excerpt: string): string =>
  excerpt
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, '$1')
    .replace(/<[^>\n]{1,12}>/g, '')
    .replace(/[*~`]+|^#+\s*/gm, '')
    .replace(/(^|[^A-Za-z0-9])_+|_+(?=$|[^A-Za-z0-9])/g, '$1');

/** Search hits are raw Markdown chunks: flatten table rows and drop their rulers before showing an excerpt. */
export const cleanSnippet = (text: string): string =>
  plainText(text.replace(/<br\s*\/?>/gi, ' ').replace(/=+>[^\n]*?<=+/g, ' '))
    .split('\n')
    .map((line) => {
      const isRow = /^\s*\|/.test(line) || /\|\s*:?-{2,}/.test(line) || (line.match(/\s\|\s/g) || []).length > 1;
      if (!isRow) return line;
      return line
        .split('|')
        .map((cell) => cell.trim())
        .filter((cell) => cell && !/^:?-{2,}:?$/.test(cell))
        .join(' · ');
    })
    .join(' ')
    .replace(/\s+/g, ' ')
    .trim();

const fold = (text: string): string =>
  text
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();

/** Surname of the first author, from either "Ashish Vaswani" or "Vaswani, Ashish". */
const leadSurname = (paper: Paper): string => {
  const lead = paper.authors[0] || '';
  return fold(lead.includes(',') ? lead.split(',')[0] : lead.split(/\s+/).pop() || '');
};

/**
 * Resolve a model-written reference to a stored paper. A full title is enough on its own;
 * a bare "Cho et al. (2014)" must name the first author and the exact year of a single paper.
 */
export function findInLibrary(entry: string, library: Paper[]): Paper | null {
  const text = ` ${fold(entry)} `;
  const byTitle = library.find((p) => {
    const title = fold(p.title);
    return title.length >= 12 && text.includes(` ${title} `);
  });
  if (byTitle) return byTitle;

  const bare = entry.match(/^\s*([^(\d]+?)[\s,]*\(?((?:19|20)\d{2})[a-z]?\)?\s*\.?\s*$/);
  if (!bare) return null;
  const lead = fold(bare[1].split(/\s+et\s+al|\s+(?:and|y|&)\s+|\s*&\s*|,/i)[0]);
  const matches = library.filter((p) => {
    const surname = leadSurname(p);
    return surname && String(p.year) === bare[2] && (lead === surname || lead.endsWith(` ${surname}`));
  });
  return matches.length === 1 ? matches[0] : null;
}

const BACK_MATTER = /^(\d+\.?\s*)?(references|bibliography|bibliograf[ií]a|referencias|acknowledge?ments?|agradecimientos|author contributions|funding|conflicts? of interest)\b/i;

export const isBackMatter = (sec: PaperSection): boolean => BACK_MATTER.test(sec.title.trim());

export const isSubstantive = (sec: PaperSection): boolean => !isBackMatter(sec) && sec.content.trim().length > 60;

/**
 * Recognise a pasted DOI or arXiv reference. arXiv-minted DOIs resolve to the arXiv id,
 * because that route also downloads the PDF.
 */
export function detectIdentifier(raw: string): string | null {
  const text = raw.trim();
  const arxiv = text.match(
    /^(?:https?:\/\/(?:www\.)?arxiv\.org\/(?:abs|pdf|html)\/|arxiv:\s*|(?:https?:\/\/(?:dx\.)?doi\.org\/)?10\.48550\/arxiv\.)?(\d{4}\.\d{4,5}(?:v\d+)?)(?:\.pdf)?$/i
  );
  if (arxiv) return arxiv[1];
  const doi = text.match(/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)?(10\.\d{4,9}\/\S+)$/i);
  return doi ? doi[1] : null;
}

/** Find an importable identifier inside a longer string such as a bibliography entry. */
export function findIdentifier(text: string): string | null {
  const arxiv = text.match(/arxiv[^\d]{0,12}(\d{4}\.\d{4,5})/i);
  if (arxiv) return arxiv[1];
  const doi = text.match(/\b10\.\d{4,9}\/[^\s"<>]+/);
  return doi ? doi[0].replace(/[.,;)\]]+$/, '') : null;
}

export function readerLanguage(paper: Paper, settings: Record<string, any>): LanguageCode {
  const lang = paper.ai_language_override || settings.ai_language || 'en';
  return String(lang).startsWith('es') ? 'es' : 'en';
}

const PROVIDER_LABELS: Record<string, string> = {
  openai: 'OpenAI',
  anthropic: 'Claude',
  gemini: 'Gemini',
  ollama: 'Ollama',
  lmstudio: 'LM Studio',
  cli_claude: 'Claude Code',
  cli_gemini: 'Gemini CLI',
};

export const providerLabel = (provider: string): string => PROVIDER_LABELS[provider] || provider;

/** `claude-sonnet-5-6` becomes `Claude Sonnet 5.6`; unknown ids are shown as they are. */
export function modelLabel(provider?: string, model?: string): string {
  if (model) {
    const claude = model.match(/claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?!\d)/i);
    if (claude) {
      const family = claude[1][0].toUpperCase() + claude[1].slice(1);
      return `Claude ${family} ${claude[2]}${claude[3] ? `.${claude[3]}` : ''}`;
    }
    return model;
  }
  return provider ? providerLabel(provider) : '';
}

/** Local servers list embedding models with the rest, but those cannot write. */
export const canWrite = (model: string): boolean => !/embed|bge-|minilm/i.test(model);

const CLOUD = new Set(['openai', 'anthropic', 'gemini']);

/** Whether anything is connected that could answer, using the same rule as the backend router. */
export const hasProvider = (settings: Record<string, any>): boolean =>
  !settings.providers ||
  Object.entries<Record<string, any>>(settings.providers).some(
    ([name, cfg]) =>
      cfg.enabled && (name.startsWith('cli_') || Boolean(CLOUD.has(name) ? cfg.api_key || cfg.has_api_key : cfg.base_url))
  );

/** Generators mark deterministic, non-AI output this way. */
export const isLocalOutput = (generatedBy?: string): boolean =>
  Boolean(generatedBy && /^local/i.test(generatedBy));
