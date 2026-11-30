import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { vi } from "vitest";
import { ApiError, api } from "../api/client";
import { ErrorBoundary, PageCrashed } from "./ErrorBoundary";

function Bomb({ explode }: { explode: boolean }) {
  if (explode) throw new Error("render failed");
  return <p>Page content</p>;
}

function Harness() {
  const [explode, setExplode] = useState(true);
  return (
    <>
      <button type="button" onClick={() => setExplode(false)}>fix</button>
      <ErrorBoundary fallback={(retry) => <PageCrashed retry={retry} />}>
        <Bomb explode={explode} />
      </ErrorBoundary>
    </>
  );
}

test("a page that throws shows the fallback instead of a blank app, and Try again recovers", async () => {
  const spy = vi.spyOn(console, "error").mockImplementation(() => {});
  render(<Harness />);
  expect(screen.getByRole("heading", { name: "This page could not be shown" })).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Nothing was changed or sent");
  await userEvent.click(screen.getByRole("button", { name: "fix" }));
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(screen.getByText("Page content")).toBeInTheDocument();
  spy.mockRestore();
});

test("ApiError carries the code and request id of the error envelope", async () => {
  const body = { detail: "Not Found", code: "not_found", request_id: "abcd1234abcd1234" };
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 404, headers: { "X-Request-ID": "abcd1234abcd1234" } }));
  vi.stubGlobal("fetch", fetchMock);
  try {
    await api.get("/v1/nothing");
    throw new Error("should have failed");
  } catch (e) {
    expect(e).toBeInstanceOf(ApiError);
    const err = e as ApiError;
    expect([err.status, err.message, err.code, err.requestId]).toEqual([404, "Not Found", "not_found", "abcd1234abcd1234"]);
  } finally {
    vi.unstubAllGlobals();
  }
});

test("an old-style error body without code still works, the id comes from the header", async () => {
  expect.assertions(1);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("Bad gateway", { status: 502, headers: { "X-Request-ID": "fromheader123456" } })));
  try {
    await api.get("/v1/anything");
  } catch (e) {
    const err = e as ApiError;
    expect([err.message, err.code, err.requestId]).toEqual(["Request failed (502)", undefined, "fromheader123456"]);
  } finally {
    vi.unstubAllGlobals();
  }
});
