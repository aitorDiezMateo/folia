import type { StudioArtifact, StudioArtifactKind, StudioArtifactVersion } from '../types/folia';

/** What the composer can build from a prompt, in the order it offers them. */
export const COMPOSER_KINDS: StudioArtifactKind[] = [
  'custom_lab',
  'algorithm',
  'architecture',
  'table_chart',
  'micro_sim',
];

/** The version on show; falls back to the newest one if the pointer is off. */
export const currentVersion = (artifact: StudioArtifact): StudioArtifactVersion | undefined =>
  artifact.versions.find((v) => v.version === artifact.current_version) ||
  artifact.versions[artifact.versions.length - 1];

/** Refinements proposed with the visual itself; the model may leave them out or malform them. */
export function suggestedRefinements(data: Record<string, any> | undefined): string[] {
  const list: unknown = data?.suggested_refinements;
  if (!Array.isArray(list)) return [];
  return list.filter((s): s is string => typeof s === 'string' && Boolean(s.trim())).slice(0, 3);
}
