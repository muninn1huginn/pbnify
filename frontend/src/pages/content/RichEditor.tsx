/**
 * The page body: a visual editor (TipTap, toolbar from the source's capabilities) and, where the source allows it,
 * the HTML itself (CodeMirror). One value, the HTML string; the server sanitises it and, on a restored page, keeps
 * every block that did not change byte for byte (apps/cms/html.py).
 *
 * A restored page can hold markup the visual editor cannot represent (figures, nested divs, forms…). Loading it
 * there would rewrite it, so such a page opens in HTML mode and says why.
 */
import { Alert, Group, SegmentedControl, Text, Tooltip } from "@mantine/core";
import { RichTextEditor, useRichTextEditorContext } from "@mantine/tiptap";
import "@mantine/tiptap/styles.css";
import { IconAlertTriangle, IconColumnInsertRight, IconLayoutBottombar, IconMessageQuestion, IconPhoto, IconPointer, IconRowInsertBottom, IconTable, IconTableOff, IconInfoSquare } from "@tabler/icons-react";
import { useEditor } from "@tiptap/react";
import { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";

import { extensionsFor, type SourceKind } from "./extensions";
import SiteImages from "./SiteImages";

const BLOCK_END = /(<\/(?:p|h[1-6]|ul|ol|li|table|thead|tbody|tr|blockquote|figure|figcaption|section|aside|article|div|pre|dl|dd|dt)>)(?!\s*\n)/gi;

/** One block a line in HTML mode (whitespace between tags means nothing to the server: apps/cms/html.py). */
const readable = (html: string) => html.replace(BLOCK_END, "$1\n");

const CodeEditor = lazy(() => import("../../files/editors").then((m) => ({ default: m.CodeEditor })));

/** Markup in the form two fragments are compared in: what the server would keep of each (see apps/cms/html.py). */
export function canonical(markup: string): string {
  const doc = new DOMParser().parseFromString(`<body>${markup}</body>`, "text/html");
  const out: string[] = [];
  const walk = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = (node.textContent ?? "").replace(/\s+/g, " ");
      if (text.trim()) out.push(text.trim());
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const el = node as Element;
    const tag = el.tagName.toLowerCase();
    if (["script", "style", "noscript", "template", "colgroup"].includes(tag)) return;
    // ProseMirror wraps each list item and cell in a <p>; the server takes it off again (apps/cms/html.py).
    const meaningful = [...el.childNodes].filter((n) => n.nodeType !== Node.TEXT_NODE || (n.textContent ?? "").trim());
    const lone = ["li", "td", "th", "dd", "dt"].includes(tag) && meaningful.length === 1 && meaningful[0].nodeName === "P";
    const skip = tag === "tbody" || (tag === "p" && !el.textContent?.trim() && !el.querySelector("img"));
    if (!skip) {
      const attrs = [...el.attributes]
        .filter((a) => !a.name.startsWith("on") && !(a.name === "style" && /^\s*min-width/.test(a.value)))
        .map((a) => `${a.name}=${a.name === "class" ? a.value.split(/\s+/).filter(Boolean).sort().join(" ") : a.value.trim()}`)
        .sort();
      out.push(`<${tag} ${attrs.join(" ")}>`);
    }
    const children = lone ? meaningful[0].childNodes : el.childNodes;
    children.forEach(walk);
    if (!skip) out.push(`</${tag}>`);
  };
  doc.body.childNodes.forEach(walk);
  return out.join("");
}

function InsertControl({ label, icon: Icon, html }: { label: string; icon: typeof IconTable; html: string }) {
  const { editor } = useRichTextEditorContext();
  return (
    <RichTextEditor.Control onClick={() => editor?.chain().focus().insertContent(html).run()} aria-label={label} title={label}>
      <Icon stroke={1.5} size={16} />
    </RichTextEditor.Control>
  );
}

/** An image from the site's library (SiteImages), or by its address on the site; with an image selected, in its place
 * (its other attributes, size and class, stay). */
function ImageControl({ site }: { site: number }) {
  const { editor } = useRichTextEditorContext();
  const [open, setOpen] = useState(false);
  const replacing = !!editor?.isActive("image");
  const put = (src: string, alt: string) => {
    if (replacing) editor?.chain().focus().updateAttributes("image", { src, alt }).run();
    else editor?.chain().focus().setImage({ src, alt }).run();
    setOpen(false);
  };
  return (
    <>
      <RichTextEditor.Control aria-label={replacing ? "Replace the image" : "Insert an image"} title={replacing ? "Replace the selected image" : "Insert an image"} onClick={() => setOpen(true)}>
        <IconPhoto stroke={1.5} size={16} />
      </RichTextEditor.Control>
      <SiteImages
        site={site}
        opened={open}
        replacing={replacing}
        currentAlt={replacing ? String(editor?.getAttributes("image").alt ?? "") : ""}
        onClose={() => setOpen(false)}
        onPick={put}
        onAddress={() => {
          const src = window.prompt("Image address (a path on the site or https://…)", replacing ? String(editor?.getAttributes("image").src ?? "") : "");
          if (!src) return;
          const alt = window.prompt("Alternative text (what the image shows)", replacing ? String(editor?.getAttributes("image").alt ?? "") : "") ?? "";
          put(src, alt);
        }}
      />
    </>
  );
}

function TableControls() {
  const { editor } = useRichTextEditorContext();
  const run = (fn: () => boolean) => () => fn();
  return (
    <RichTextEditor.ControlsGroup>
      <RichTextEditor.Control title="Insert a table" aria-label="Insert a table" onClick={run(() => !!editor?.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run())}>
        <IconTable stroke={1.5} size={16} />
      </RichTextEditor.Control>
      <RichTextEditor.Control title="Add a row" aria-label="Add a row" disabled={!editor?.can().addRowAfter()} onClick={run(() => !!editor?.chain().focus().addRowAfter().run())}>
        <IconRowInsertBottom stroke={1.5} size={16} />
      </RichTextEditor.Control>
      <RichTextEditor.Control title="Add a column" aria-label="Add a column" disabled={!editor?.can().addColumnAfter()} onClick={run(() => !!editor?.chain().focus().addColumnAfter().run())}>
        <IconColumnInsertRight stroke={1.5} size={16} />
      </RichTextEditor.Control>
      <RichTextEditor.Control title="Delete the table" aria-label="Delete the table" disabled={!editor?.can().deleteTable()} onClick={run(() => !!editor?.chain().focus().deleteTable().run())}>
        <IconTableOff stroke={1.5} size={16} />
      </RichTextEditor.Control>
    </RichTextEditor.ControlsGroup>
  );
}

export default function RichEditor({
  site,
  kind,
  nodes,
  htmlMode,
  initial,
  onChange,
  onSave,
}: {
  site: number;
  kind: SourceKind;
  nodes: string[];
  htmlMode: boolean;
  /** the body as loaded; remount (key) to load another page */
  initial: string;
  onChange: (html: string) => void;
  onSave: () => void;
}) {
  const has = (n: string) => nodes.includes(n);
  const extensions = useMemo(() => extensionsFor(kind, nodes, "Write the page…"), [kind, nodes]);
  const value = useRef(initial);
  const editor = useEditor({
    extensions,
    content: initial,
    shouldRerenderOnTransaction: true, // the toolbar shows what is active at the cursor (TipTap 2's behaviour)
    onUpdate: ({ editor: e }) => {
      value.current = e.getHTML();
      onChange(value.current);
    },
  });
  // Would the visual editor keep this page's markup? Decided once, on what was loaded.
  const lossy = useMemo(() => (editor && htmlMode ? canonical(editor.getHTML()) !== canonical(initial) : false), [editor, htmlMode, initial]);
  const [mode, setMode] = useState<"visual" | "html">("visual");
  const [htmlKey, setHtmlKey] = useState(0);
  useEffect(() => {
    if (lossy) setMode("html");
  }, [lossy]);

  const toVisual = () => {
    if (canonical(value.current) !== canonical(editor?.getHTML() ?? "") && lossy && !window.confirm("The visual editor cannot keep all of this page's markup: switching rewrites what it cannot show. Switch anyway?")) return;
    editor?.commands.setContent(value.current, { emitUpdate: false });
    setMode("visual");
  };
  const toHtml = () => {
    setHtmlKey((k) => k + 1);
    setMode("html");
  };

  return (
    <div>
      {htmlMode && (
        <Group justify="space-between" mb={6}>
          <SegmentedControl
            size="xs"
            value={mode}
            onChange={(v) => (v === "html" ? toHtml() : toVisual())}
            data={[
              { value: "visual", label: "Visual" },
              { value: "html", label: "HTML" },
            ]}
          />
          {lossy && (
            <Tooltip label="Figures, nested blocks or embeds the visual editor would rewrite. Edit them here as HTML." multiline w={320}>
              <Text size="xs" c="orange.8">
                <IconAlertTriangle size={13} style={{ verticalAlign: -2 }} /> opened as HTML: the visual editor would change this page's markup
              </Text>
            </Tooltip>
          )}
        </Group>
      )}
      {mode === "html" ? (
        <div style={{ height: 520, border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }}>
          <Suspense fallback={<Text size="sm" c="dimmed" p="sm">Loading…</Text>}>
            <CodeEditor
              key={htmlKey}
              initial={readable(value.current)}
              language="html"
              onSave={onSave}
              onChange={(html) => {
                value.current = html;
                onChange(html);
              }}
            />
          </Suspense>
        </div>
      ) : (
        <RichTextEditor
          editor={editor}
          onKeyDownCapture={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
              e.preventDefault();
              onSave();
            }
          }}
          styles={{ content: { minHeight: 480 } }}
        >
          <RichTextEditor.Toolbar sticky stickyOffset={0}>
            <RichTextEditor.ControlsGroup>
              <RichTextEditor.Bold />
              <RichTextEditor.Italic />
              {has("underline") && <RichTextEditor.Underline />}
              {has("strike") && <RichTextEditor.Strikethrough />}
              {has("subscript") && <RichTextEditor.Subscript />}
              {has("superscript") && <RichTextEditor.Superscript />}
              {has("code") && <RichTextEditor.Code />}
              <RichTextEditor.ClearFormatting />
            </RichTextEditor.ControlsGroup>
            <RichTextEditor.ControlsGroup>
              {has("heading1") && <RichTextEditor.H1 />}
              <RichTextEditor.H2 />
              <RichTextEditor.H3 />
              <RichTextEditor.H4 />
            </RichTextEditor.ControlsGroup>
            <RichTextEditor.ControlsGroup>
              <RichTextEditor.BulletList />
              <RichTextEditor.OrderedList />
              <RichTextEditor.Blockquote />
              {has("codeBlock") && <RichTextEditor.CodeBlock />}
              {has("horizontalRule") && <RichTextEditor.Hr />}
            </RichTextEditor.ControlsGroup>
            <RichTextEditor.ControlsGroup>
              <RichTextEditor.Link />
              <RichTextEditor.Unlink />
              {has("image") && <ImageControl site={site} />}
            </RichTextEditor.ControlsGroup>
            {has("table") && <TableControls />}
            {kind === "ai" && (
              <RichTextEditor.ControlsGroup>
                <InsertControl label="Insert an FAQ" icon={IconMessageQuestion} html={'<section data-block="faq"><h2>FAQ</h2><h3>Question?</h3><p>Answer.</p></section><p></p>'} />
                <InsertControl label="Insert a callout" icon={IconInfoSquare} html={'<aside data-block="callout"><p>Worth knowing…</p></aside><p></p>'} />
                <InsertControl label="Insert a call to action (a link inside the site)" icon={IconPointer} html={'<p data-block="cta"><a href="/">Read more</a></p><p></p>'} />
              </RichTextEditor.ControlsGroup>
            )}
            <RichTextEditor.ControlsGroup ml="auto">
              <RichTextEditor.Undo />
              <RichTextEditor.Redo />
            </RichTextEditor.ControlsGroup>
          </RichTextEditor.Toolbar>
          <RichTextEditor.Content />
        </RichTextEditor>
      )}
      {kind === "ai" && (
        <Alert mt={6} variant="light" color="gray" icon={<IconLayoutBottombar size={16} />} p="xs">
          <Text size="xs">The page is built from blocks: headings, paragraphs, lists, quotes, FAQ, callouts and calls to action. Other formatting is not kept.</Text>
        </Alert>
      )}
    </div>
  );
}
