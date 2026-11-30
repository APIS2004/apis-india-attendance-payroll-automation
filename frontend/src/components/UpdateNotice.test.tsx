import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { UpdateNotice } from "./UpdateNotice";

const health = (version: string | null) =>
  new Response(JSON.stringify(version ? { status: "ok", version } : { status: "ok" }), { status: 200 });

function serve(versions: (string | null)[]) {
  const queue = [...versions];
  return vi.spyOn(globalThis, "fetch").mockImplementation(() => Promise.resolve(health(queue.length > 1 ? queue.shift()! : queue[0]!)));
}

function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  act(() => { document.dispatchEvent(new Event("visibilitychange")); });
}

function shell(reload: () => void) {
  return render(
    <MemoryRouter initialEntries={["/a"]}>
      <UpdateNotice reload={reload} />
      <Routes>
        <Route path="/a" element={<Link to="/b">go to b</Link>} />
        <Route path="/b" element={<p>page b</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => { vi.restoreAllMocks(); setVisibility("visible"); });

test("a tab in use shows a notice when a new build is live and loads it on the next page change", async () => {
  serve(["abc123", "def456"]);
  const reload = vi.fn();
  shell(reload);
  await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
  setVisibility("visible");                                  // coming back to the tab checks again
  expect(await screen.findByRole("status")).toHaveTextContent("A new version of the HR Command Centre is live");
  expect(reload).not.toHaveBeenCalled();                     // nothing typed on this page is lost
  await userEvent.click(screen.getByRole("link", { name: "go to b" }));
  expect(reload).toHaveBeenCalledTimes(1);
});

test("a tab in the background reloads straight away at the next minute check", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    serve(["abc123", "def456"]);
    const reload = vi.fn();
    shell(reload);
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test("the same version, or a server without one, changes nothing", async () => {
  serve(["abc123", "abc123", null]);
  const reload = vi.fn();
  shell(reload);
  await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
  setVisibility("visible");
  setVisibility("visible");
  await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(3));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  expect(reload).not.toHaveBeenCalled();
});
