/**
 * CodeMirror 6 editor and diff view. Loaded on demand (see FileEditor): the main bundle does not carry them.
 * basicSetup brings line numbers, search and replace (Mod-F / Mod-Alt-F), bracket matching and undo history.
 */
import { css } from "@codemirror/lang-css";
import { html } from "@codemirror/lang-html";
import { javascript } from "@codemirror/lang-javascript";
import { json } from "@codemirror/lang-json";
import { markdown } from "@codemirror/lang-markdown";
import { xml } from "@codemirror/lang-xml";
import { yaml } from "@codemirror/lang-yaml";
import { MergeView, unifiedMergeView } from "@codemirror/merge";
import { Compartment, EditorState, type Extension } from "@codemirror/state";
import { oneDark } from "@codemirror/theme-one-dark";
import { EditorView, keymap } from "@codemirror/view";
import { useComputedColorScheme } from "@mantine/core";
import { basicSetup } from "codemirror";
import { useEffect, useRef } from "react";

import type { Language } from "./api";

const LANGUAGES: Record<Language, () => Extension> = {
  html: () => html(),
  css: () => css(),
  javascript: () => javascript(),
  json: () => json(),
  yaml: () => yaml(),
  markdown: () => markdown(),
  xml: () => xml(),
  text: () => [],
};

function useTheme(): Extension {
  return useComputedColorScheme("light") === "dark" ? oneDark : [];
}

const fill = EditorView.theme({ "&": { height: "100%" }, ".cm-scroller": { overflow: "auto" } });

/**
 * Uncontrolled: `initial` seeds the document once (remount with a new key to load another file); every change
 * goes to onChange. Mod-S calls onSave instead of the browser's "save page".
 */
export function CodeEditor({ initial, language, onChange, onSave, readOnly = false }: {
  initial: string;
  language: Language;
  onChange: (doc: string) => void;
  onSave: () => void;
  readOnly?: boolean;
}) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const theme = useRef(new Compartment());
  const handlers = useRef({ onChange, onSave });
  handlers.current = { onChange, onSave };
  const themeExt = useTheme();

  useEffect(() => {
    view.current = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: initial,
        extensions: [
          keymap.of([{ key: "Mod-s", preventDefault: true, run: () => (handlers.current.onSave(), true) }]),
          basicSetup,
          LANGUAGES[language](),
          theme.current.of(themeExt),
          fill,
          EditorState.readOnly.of(readOnly),
          EditorView.updateListener.of((u) => u.docChanged && handlers.current.onChange(u.state.doc.toString())),
        ],
      }),
    });
    view.current.focus();
    return () => view.current?.destroy();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seeded once; a new file remounts the component
  }, []);

  useEffect(() => {
    view.current?.dispatch({ effects: theme.current.reconfigure(themeExt) });
  }, [themeExt]);

  return <div ref={host} style={{ height: "100%" }} />;
}

/** Read-only comparison: side by side (a on the left), or unified (b with a's removed lines shown inline). */
export function DiffView({ a, b, language, unified = false }: { a: string; b: string; language: Language; unified?: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const themeExt = useTheme();

  useEffect(() => {
    const common = [basicSetup, LANGUAGES[language](), themeExt, fill, EditorState.readOnly.of(true), EditorView.editable.of(false)];
    if (unified) {
      const view = new EditorView({
        parent: host.current!,
        state: EditorState.create({ doc: b, extensions: [...common, unifiedMergeView({ original: a, mergeControls: false })] }),
      });
      return () => view.destroy();
    }
    const merge = new MergeView({ parent: host.current!, a: { doc: a, extensions: common }, b: { doc: b, extensions: common }, collapseUnchanged: { margin: 3 } });
    return () => merge.destroy();
  }, [a, b, language, unified, themeExt]);

  return <div ref={host} style={{ height: "100%", overflow: "auto" }} />;
}
