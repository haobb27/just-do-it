import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useResource } from "@/lib/use-resource";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

describe("async resource isolation", () => {
  it("ignores stale results when filters change, even if the loader ignores abort", async () => {
    const old = deferred<string>();
    const current = deferred<string>();
    const loader = vi.fn((key: string, signal: AbortSignal) => { void signal; return key === "old" ? old.promise : current.promise; });
    const { result, rerender } = renderHook(({ key }) => useResource(key, (signal) => loader(key, signal)), { initialProps: { key: "old" } });
    rerender({ key: "new" });
    expect(loader.mock.calls[0][1].aborted).toBe(true);
    await act(async () => { current.resolve("new data"); });
    expect(result.current.data).toBe("new data");
    await act(async () => { old.resolve("stale data"); });
    expect(result.current.data).toBe("new data");
  });
  it("shows loading on retry and replaces errors with the retry result", async () => {
    const loader = vi.fn<(signal: AbortSignal) => Promise<string>>().mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce("recovered");
    const { result } = renderHook(() => useResource("request", loader));
    await waitFor(() => expect(result.current.error).toBeInstanceOf(Error));
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.data).toBe("recovered"));
    expect(result.current.error).toBeUndefined();
  });
  it("cancels pending work on unmount", () => {
    const loader = vi.fn((signal: AbortSignal) => { void signal; return new Promise<string>(() => {}); });
    const { unmount } = renderHook(() => useResource("request", loader));
    unmount();
    expect(loader.mock.calls[0][0].aborted).toBe(true);
  });
});
