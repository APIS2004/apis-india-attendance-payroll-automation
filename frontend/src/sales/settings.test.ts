import { parseCcLines } from "./pages";

test("CC for one recipient: one line each, email then a colon then the CC list; empty or broken lines are dropped", () => {
  expect(parseCcLines("Head.One@example.com: a@example.com, b@example.com\n\nno colon here\nlead@example.com:\n x@example.com : c@example.com"))
    .toEqual({ "head.one@example.com": ["a@example.com", "b@example.com"], "x@example.com": ["c@example.com"] });
});
