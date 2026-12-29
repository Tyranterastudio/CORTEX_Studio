import { EditorView } from "@codemirror/view";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { CodeEditor } from "./CodeEditor";

let root: Root;
let given: string[];
const show = (value: string) => act(() => root.render(<CodeEditor label="Text" value={value} onChange={(text) => given.push(text)} />));
const editor = () => EditorView.findFromDOM(document.body) ?? expect.fail("no editor");
const type = (insert: string) => editor().dispatch({ changes: { from: editor().state.doc.length, insert } });
const shown = () => editor().state.doc.toString();

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  given = [];
  root = createRoot(document.body.appendChild(document.createElement("div")));
  show("");
});
afterEach(() => {
  act(() => root.unmount());
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

test("typing faster than the page renders loses nothing", () => {
  type("a");
  type("b");
  show("a");
  expect(shown()).toBe("ab");
  show("ab");
  type("c");
  expect(given).toEqual(["a", "ab", "abc"]);
});

test("text that comes from elsewhere replaces what is there, also text that was typed before", () => {
  type("a");
  type("b");
  show("ab");
  show("a");
  expect(shown()).toBe("a");
  show("reset");
  expect(shown()).toBe("reset");
});
