"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// Keying the visible state prevents old filters/IDs flashing before effect cleanup.
export function useResource<T>(key: string, loader: (signal: AbortSignal) => Promise<T>) {
  const [revision, setRevision] = useState(0);
  const identity = `${key}:${revision}`;
  const loadRef = useRef(loader);
  loadRef.current = loader;
  const [state, setState] = useState<{ identity: string; data?: T; error?: unknown; loading: boolean }>({ identity, loading: true });
  useEffect(() => {
    const controller = new AbortController();
    setState({ identity, loading: true });
    loadRef.current(controller.signal).then(
      (data) => { if (!controller.signal.aborted) setState({ identity, data, loading: false }); },
      (error: unknown) => { if (!controller.signal.aborted) setState({ identity, error, loading: false }); },
    );
    return () => controller.abort();
  }, [identity]);
  const reload = useCallback(() => setRevision((value) => value + 1), []);
  return { ...(state.identity === identity ? state : { loading: true, data: undefined, error: undefined }), reload };
}
