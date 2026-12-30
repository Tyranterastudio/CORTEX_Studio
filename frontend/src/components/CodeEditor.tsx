import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { json } from "@codemirror/lang-json";
import { bracketMatching, HighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { search, searchKeymap } from "@codemirror/search";
import { Compartment, EditorState, type Extension } from "@codemirror/state";
import { Decoration, EditorView, keymap, lineNumbers, MatchDecorator, ViewPlugin, type DecorationSet, type ViewUpdate } from "@codemirror/view";
import { tags } from "@lezer/highlight";
import { useEffect, useRef } from "react";

const highlight = HighlightStyle.define([
  { tag: tags.propertyName, color: "#8fd0ef" },
  { tag: tags.string, color: "#f2c98a" },
  { tag: [tags.number, tags.bool, tags.null], color: "#c9b6f7" },
]);

/** `{{> name }}` puts a fragment in. Its key is written one way, however it is spaced. */
const nameIn = (placeholder: string) => placeholder.replace(/^>\s*/, "> ");

/** Marks {{variables}} and {{> fragments}}: known names in one style, names nothing declares in another. */
function variableMarks(known: ReadonlySet<string>): Extension {
  const matcher = new MatchDecorator({
    regexp: /\{\{\s*(.*?)\s*\}\}/g,
    decoration: (match) =>
      Decoration.mark({ class: known.has(nameIn(match[1] ?? "")) ? "cm-variable" : "cm-variable unknown" }),
  });
  return ViewPlugin.fromClass(
    class {
      marks: DecorationSet;
      constructor(view: EditorView) {
        this.marks = matcher.createDeco(view);
      }
      update(update: ViewUpdate) {
        this.marks = matcher.updateDeco(update, this.marks);
      }
    },
    { decorations: (plugin) => plugin.marks },
  );
}

interface Props {
  label: string;
  value: string;
  onChange: (value: string) => void;
  language?: "text" | "json";
  /** Names to mark as known. A fragment is `> name`. */
  variables?: ReadonlySet<string>;
  readOnly?: boolean;
  invalid?: boolean;
  describedBy?: string | undefined;
  minLines?: number;
}

export function CodeEditor({
  label,
  value,
  onChange,
  language = "text",
  variables,
  readOnly = false,
  invalid = false,
  describedBy,
  minLines = 4,
}: Props) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView>(null);
  const latest = useRef(onChange);
  const initial = useRef(value);
  // What was typed and has not come back as `value` yet, oldest first.
  const typed = useRef<string[]>([]);
  const dynamic = useRef(new Compartment());

  useEffect(() => {
    latest.current = onChange;
  });

  useEffect(() => {
    if (!host.current) return;
    const editor = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: initial.current,
        extensions: [
          lineNumbers(),
          history(),
          bracketMatching(),
          search({ top: true }),
          // Tab is left alone so keyboard users can move on; indentation is by spaces.
          keymap.of([...defaultKeymap, ...historyKeymap, ...searchKeymap]),
          EditorView.lineWrapping,
          syntaxHighlighting(highlight),
          language === "json" ? json() : [],
          dynamic.current.of([]),
          EditorView.updateListener.of((update) => {
            if (!update.docChanged) return;
            const text = update.state.doc.toString();
            typed.current.push(text);
            latest.current(text);
          }),
        ],
      }),
    });
    view.current = editor;
    return () => {
      // Kept so React's development remount starts from the current text.
      initial.current = editor.state.doc.toString();
      editor.destroy();
    };
  }, [language]);

  useEffect(() => {
    const editor = view.current;
    if (!editor) return;
    // Someone who types fast can be ahead of `value`. Putting that back would lose what they typed.
    const behind = typed.current.indexOf(value);
    if (behind >= 0) {
      typed.current.splice(0, behind + 1);
    } else if (editor.state.doc.toString() !== value) {
      editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: value } });
      typed.current = [];
    }
  }, [value]);

  useEffect(() => {
    view.current?.dispatch({
      effects: dynamic.current.reconfigure([
        EditorState.readOnly.of(readOnly),
        EditorView.contentAttributes.of({
          "aria-label": label,
          "aria-readonly": String(readOnly),
          "aria-invalid": String(invalid),
          ...(describedBy ? { "aria-describedby": describedBy } : {}),
        }),
        variables ? variableMarks(variables) : [],
      ]),
    });
  }, [label, readOnly, invalid, describedBy, variables, language]);

  return (
    <div
      ref={host}
      className={`code-editor${invalid ? " invalid" : ""}`}
      style={{ "--min-lines": minLines } as React.CSSProperties}
    />
  );
}
