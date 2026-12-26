import { describe, expect, it, vi } from "vitest";
import { CLIENT_BUILD_META } from "./protocol";
import { checkClientBuild, loadedClientBuild, shouldReload, type BuildCheck } from "./client-build";

describe("shouldReload", () => {
  it("keeps the page when the daemon serves the build it loaded", () => {
    expect(shouldReload("aaa", "aaa", null)).toBe(false);
  });

  it("reloads when the daemon serves a different build", () => {
    expect(shouldReload("aaa", "bbb", null)).toBe(true);
  });

  it("does not reload twice for the same served build", () => {
    expect(shouldReload("aaa", "bbb", "bbb")).toBe(false);
  });

  it("reloads again for a newer build than the one it last reloaded for", () => {
    expect(shouldReload("aaa", "ccc", "bbb")).toBe(true);
  });

  it("keeps the page when the daemon is unreachable or serves no client", () => {
    expect(shouldReload("aaa", null, null)).toBe(false);
  });

  it("keeps the page when it was not served by the daemon", () => {
    expect(shouldReload(null, "bbb", null)).toBe(false);
  });
});

function harness(loaded: string | null, served: () => Promise<string | null>) {
  let stored: string | null = null;
  const check: BuildCheck = {
    loaded,
    fetchServed: vi.fn(served),
    reloadedFor: { get: () => stored, set: (v) => void (stored = v) },
    reload: vi.fn(),
  };
  return check;
}

describe("checkClientBuild", () => {
  it("reloads once for a new build, not on every later check", async () => {
    const check = harness("aaa", async () => "bbb");
    await checkClientBuild(check);
    await checkClientBuild(check);
    expect(check.reload).toHaveBeenCalledTimes(1);
  });

  it("leaves the page alone when the build matches", async () => {
    const check = harness("aaa", async () => "aaa");
    await checkClientBuild(check);
    expect(check.reload).not.toHaveBeenCalled();
  });

  it("leaves the page alone when the daemon is unreachable", async () => {
    const check = harness("aaa", () => Promise.reject(new TypeError("Failed to fetch")));
    await checkClientBuild(check);
    expect(check.reload).not.toHaveBeenCalled();
  });

  it("does not ask the daemon when the page was not served by it", async () => {
    const check = harness(null, async () => "bbb");
    await checkClientBuild(check);
    expect(check.fetchServed).not.toHaveBeenCalled();
    expect(check.reload).not.toHaveBeenCalled();
  });

  it("does not reload when it cannot remember having reloaded", async () => {
    const check = harness("aaa", async () => "bbb");
    check.reloadedFor.set = () => {
      throw new DOMException("denied", "SecurityError");
    };
    await checkClientBuild(check);
    expect(check.reload).not.toHaveBeenCalled();
  });
});

describe("loadedClientBuild", () => {
  it("reads the build the daemon stamped into the shell", () => {
    const meta = document.createElement("meta");
    meta.name = CLIENT_BUILD_META;
    meta.content = "abc123";
    document.head.append(meta);
    try {
      expect(loadedClientBuild()).toBe("abc123");
    } finally {
      meta.remove();
    }
  });

  it("is null for a page the daemon did not serve", () => {
    expect(loadedClientBuild()).toBeNull();
  });
});
