import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, isMissingEndpoint } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { StudioArtifact, StudioArtifactKind, StudioLaunchDraft } from '../../types/folia';

/** An artifact being built. It holds a place in the strip, so the reader can look at something else meanwhile. */
export interface ArtifactJob {
  id: string;
  kind: StudioArtifactKind;
  prompt: string;
  run: () => Promise<StudioArtifact>;
  /** What to put back in the composer if the build fails. */
  draft?: Omit<StudioLaunchDraft, 'token'>;
  error?: string;
}

interface Options {
  /** Must be stable; a new function loads another list. */
  fetchList: () => Promise<StudioArtifact[]>;
  /** The list is read again every time this turns true. */
  active: boolean;
  /** A build finished: whoever was looking at the job should now see the artifact. */
  onBuilt: (jobId: string, artifact: StudioArtifact) => void;
}

const newestFirst = (list: StudioArtifact[]) =>
  [...list].sort((a, b) => b.created_at.localeCompare(a.created_at));

/** Saved artifacts of a paper or a project, with everything the reader can do to them. */
export function useArtifacts({ fetchList, active, onBuilt }: Options) {
  const { t } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const [artifacts, setArtifacts] = useState<StudioArtifact[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [jobs, setJobs] = useState<ArtifactJob[]>([]);
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  /** Counts local changes, so a list requested before one of them never overwrites it. */
  const edits = useRef(0);

  const [reads, setReads] = useState(0);
  const reload = useCallback(() => setReads((n) => n + 1), []);

  const builtRef = useRef(onBuilt);
  useEffect(() => {
    builtRef.current = onBuilt;
  });

  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const fail = useCallback(
    (err: unknown) => notify((err instanceof Error && err.message) || t('app.requestFailed'), 'error'),
    [notify, t]
  );

  useEffect(() => {
    if (!active) return;
    let live = true;
    const load = async (): Promise<void> => {
      const before = edits.current;
      try {
        const list = await fetchList();
        if (!live) return;
        if (before !== edits.current) return load();
        setArtifacts(newestFirst(list));
      } catch (err) {
        if (live && !isMissingEndpoint(err)) fail(err);
      }
      if (live) setLoaded(true);
    };
    void load();
    return () => {
      live = false;
    };
  }, [active, fetchList, fail, reads]);

  const upsert = useCallback((artifact: StudioArtifact) => {
    edits.current += 1;
    setArtifacts((prev) =>
      prev.some((a) => a.id === artifact.id)
        ? prev.map((a) => (a.id === artifact.id ? artifact : a))
        : [artifact, ...prev]
    );
  }, []);

  /** Runs one request under a busy key; answers null, after telling the reader, if it fails. */
  const guard = useCallback(
    async <T,>(key: string, task: () => Promise<T>): Promise<T | null> => {
      setBusy((prev) => new Set(prev).add(key));
      try {
        return await task();
      } catch (err) {
        fail(err);
        return null;
      } finally {
        setBusy((prev) => {
          const next = new Set(prev);
          next.delete(key);
          return next;
        });
      }
    },
    [fail]
  );

  const runJob = useCallback(
    async (job: ArtifactJob) => {
      setJobs((prev) => [{ ...job, error: undefined }, ...prev.filter((j) => j.id !== job.id)]);
      try {
        const artifact = await job.run();
        if (!mounted.current) {
          // The reader left while it was being built; it is saved and waits in the Studio.
          notify(t('studio.ready', { title: artifact.title }), 'success');
          return;
        }
        upsert(artifact);
        setJobs((prev) => prev.filter((j) => j.id !== job.id));
        builtRef.current(job.id, artifact);
      } catch (err) {
        if (!mounted.current) return fail(err);
        const error = (err instanceof Error && err.message) || t('app.requestFailed');
        setJobs((prev) => prev.map((j) => (j.id === job.id ? { ...j, error } : j)));
      }
    },
    [upsert, notify, fail, t]
  );

  /** Starts building and returns the id to show meanwhile. */
  const build = useCallback(
    (job: Omit<ArtifactJob, 'id' | 'error'>): string => {
      const id = `job:${crypto.randomUUID()}`;
      void runJob({ ...job, id });
      return id;
    },
    [runJob]
  );

  const dismissJob = useCallback((id: string) => setJobs((prev) => prev.filter((j) => j.id !== id)), []);

  const refine = useCallback(
    async (artifact: StudioArtifact, instruction: string, language: string) => {
      const next = await guard(artifact.id, () => api.refineArtifact(artifact.id, { instruction, language }));
      if (!next) return false;
      upsert(next);
      const latest = next.versions.find((v) => v.version === next.current_version);
      if (typeof latest?.data?.note === 'string' && latest.data.note.trim()) {
        notify(latest.data.note.trim(), 'info');
      }
      return true;
    },
    [guard, upsert, notify]
  );

  /** Every version is already here, so switching shows at once and is saved behind it. */
  const selectVersion = useCallback(
    async (artifact: StudioArtifact, version: number) => {
      const show = (v: number) => {
        edits.current += 1;
        setArtifacts((prev) => prev.map((a) => (a.id === artifact.id ? { ...a, current_version: v } : a)));
      };
      show(version);
      try {
        await api.updateArtifact(artifact.id, { current_version: version });
      } catch (err) {
        show(artifact.current_version);
        fail(err);
      }
    },
    [fail]
  );

  const remove = useCallback(
    async (artifact: StudioArtifact) => {
      const done = await guard(artifact.id, () => api.deleteArtifact(artifact.id));
      if (!done) return false;
      edits.current += 1;
      setArtifacts((prev) => prev.filter((a) => a.id !== artifact.id));
      return true;
    },
    [guard]
  );

  return {
    artifacts,
    loaded,
    jobs,
    busy,
    reload,
    guard,
    upsert,
    build,
    retryJob: runJob,
    dismissJob,
    refine,
    selectVersion,
    remove,
  };
}
