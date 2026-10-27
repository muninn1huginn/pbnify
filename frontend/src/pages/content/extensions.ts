/**
 * The editor's schema, from what the page's source allows (apps/cms/sources.py → capabilities.nodes).
 *
 * Nothing here may leave a mark on a published page: links get no rel/target of the editor's own, a restored
 * page keeps its own classes, ids and styles on the blocks it had, and the AI blocks (FAQ, callout, call to
 * action) carry data-block only between the editor and the server, which builds the page from blocks.
 */
import { Extension, Node, mergeAttributes, type AnyExtension } from "@tiptap/core";
import { Link } from "@mantine/tiptap";
import Image from "@tiptap/extension-image";
import Subscript from "@tiptap/extension-subscript";
import Superscript from "@tiptap/extension-superscript";
import { Table, TableCell, TableHeader, TableRow } from "@tiptap/extension-table";
import Underline from "@tiptap/extension-underline";
import { Placeholder } from "@tiptap/extensions";
import StarterKit from "@tiptap/starter-kit";

export type SourceKind = "wayback" | "ai";

const KEPT_ATTRIBUTES = ["class", "id", "style", "align", "title", "lang", "dir"];
const BLOCK_TYPES = ["paragraph", "heading", "bulletList", "orderedList", "listItem", "blockquote", "table", "tableRow",
  "tableCell", "tableHeader", "codeBlock", "horizontalRule"];

/** A restored page's own attributes on its blocks, read and written back as they were. */
const KeepAttributes = Extension.create({
  name: "keepAttributes",
  addGlobalAttributes() {
    return [
      {
        types: BLOCK_TYPES,
        attributes: Object.fromEntries(
          KEPT_ATTRIBUTES.map((name) => [
            name,
            {
              default: null,
              parseHTML: (el: HTMLElement) => el.getAttribute(name),
              renderHTML: (attrs: Record<string, string | null>) => (attrs[name] ? { [name]: attrs[name] } : {}),
            },
          ]),
        ),
      },
    ];
  },
});

/** Images keep their size, loading and class: dropping them would reflow a restored page. */
const PageImage = Image.extend({
  addAttributes() {
    const keep = (name: string) => ({
      default: null,
      parseHTML: (el: HTMLElement) => el.getAttribute(name),
      renderHTML: (attrs: Record<string, string | null>) => (attrs[name] ? { [name]: attrs[name] } : {}),
    });
    return { ...this.parent?.(), width: keep("width"), height: keep("height"), loading: keep("loading"), class: keep("class") };
  },
}).configure({ inline: true, allowBase64: true });

function dataBlock(name: string, tag: string, kind: string, content: string, group = "block") {
  return Node.create({
    name,
    group,
    content,
    defining: true,
    parseHTML: () => [{ tag: `${tag}[data-block="${kind}"]`, priority: 100 }],
    renderHTML: ({ HTMLAttributes }) => [tag, mergeAttributes(HTMLAttributes, { "data-block": kind }), 0],
  });
}

/** An attribute kept as it is: what the editor does not show of a block, carried through it to the server. */
const kept = (name: string, fallback: string | null = null) => ({
  default: fallback,
  parseHTML: (el: HTMLElement) => el.getAttribute(name) ?? fallback,
  renderHTML: (attrs: Record<string, string | null>) => (attrs[name] != null ? { [name]: attrs[name] } : {}),
});

// Styled in the editor by [data-block]; the server reads data-block and builds the page from blocks.
export const Faq = Node.create({
  name: "faq",
  group: "block",
  content: "block+",
  defining: true,
  // folded or not is set in the Visual Editor: kept here as it is
  addAttributes: () => ({ "data-collapse": kept("data-collapse") }),
  parseHTML: () => [{ tag: 'section[data-block="faq"]', priority: 100 }],
  renderHTML: ({ HTMLAttributes }) => ["section", mergeAttributes(HTMLAttributes, { "data-block": "faq" }), 0],
});
// Tabs: a heading per tab, its paragraphs after it; one shown at a time on the site (built there, not here).
export const Tabs = dataBlock("tabs", "section", "tabs", "block+");
// A navigation: a list of links to the site's pages; its name for screen readers kept.
export const Navigation = Node.create({
  name: "navigationBlock",
  group: "block",
  content: "block+",
  defining: true,
  addAttributes: () => ({ "data-label": kept("data-label", "") }),
  parseHTML: () => [{ tag: 'section[data-block="navigation"]', priority: 100 }],
  renderHTML: ({ HTMLAttributes }) => ["section", mergeAttributes(HTMLAttributes, { "data-block": "navigation" }), 0],
});
export const Callout = dataBlock("callout", "aside", "callout", "paragraph+");
export const Cta = dataBlock("cta", "p", "cta", "text*");
// The Visual Editor's container: kept around its blocks here; its layout is edited there.
export const Section = dataBlock("section", "section", "section", "block+");

// The Visual Editor's blocks: their words edited here, what they are (a variant, a link, a header row) kept.
export const LinkBlock = Node.create({
  name: "linkBlock",
  group: "block",
  content: "text*",
  marks: "link",
  defining: true,
  addAttributes: () => ({ "data-rel": kept("data-rel") }),
  parseHTML: () => [{ tag: 'p[data-block="link"]', priority: 100 }],
  renderHTML: ({ HTMLAttributes }) => ["p", mergeAttributes(HTMLAttributes, { "data-block": "link" }), 0],
});
export const IconBlock = Node.create({
  name: "iconBlock",
  group: "block",
  content: "text*",
  marks: "",
  defining: true,
  addAttributes: () => ({ "data-icon": kept("data-icon", "check"), "data-size": kept("data-size", "md") }),
  parseHTML: () => [{ tag: 'p[data-block="icon"]', priority: 100 }],
  renderHTML: ({ HTMLAttributes }) => ["p", mergeAttributes(HTMLAttributes, { "data-block": "icon" }), 0],
});
export const ButtonBlock = Node.create({
  name: "buttonBlock",
  group: "block",
  content: "text*",
  marks: "link",
  defining: true,
  addAttributes: () => ({ "data-variant": kept("data-variant", "primary") }),
  parseHTML: () => [{ tag: 'p[data-block="button"]', priority: 100 }],
  renderHTML: ({ HTMLAttributes }) => ["p", mergeAttributes(HTMLAttributes, { "data-block": "button" }), 0],
});
export const CardBlock = Node.create({
  name: "cardBlock",
  group: "block",
  content: "block+",
  defining: true,
  addAttributes: () => ({ "data-href": kept("data-href", ""), "data-link": kept("data-link", "") }),
  parseHTML: () => [{ tag: 'aside[data-block="card"]', priority: 100 }],
  renderHTML: ({ HTMLAttributes }) => ["aside", mergeAttributes(HTMLAttributes, { "data-block": "card" }), 0],
});
export const DividerBlock = Node.create({
  name: "dividerBlock",
  group: "block",
  atom: true,
  addAttributes: () => ({ "data-block": kept("data-block", "divider") }),
  parseHTML: () => [{ tag: 'hr[data-block="divider"]' }, { tag: 'hr[data-block="space"]' }],
  renderHTML: ({ HTMLAttributes }) => ["hr", HTMLAttributes],
});
/** A table of plain text: its caption and whether its first row is a header, kept. */
export const AiTable = Table.extend({
  addAttributes() {
    return { ...this.parent?.(), "data-block": kept("data-block", "table"), "data-caption": kept("data-caption", ""), "data-header": kept("data-header") };
  },
}).configure({ resizable: false });

/** The Visual Editor's image block: one image of the site's library, shown here and kept whole (its asset, alt text
 * and caption are changed in the Visual Editor; here it may be moved or deleted). */
export const ImageBlock = Node.create({
  name: "imageBlock",
  group: "block",
  atom: true,
  draggable: true,
  addAttributes: () => ({
    asset: { default: null, parseHTML: (el: HTMLElement) => el.getAttribute("data-asset") },
    alt: { default: "", parseHTML: (el: HTMLElement) => el.getAttribute("data-alt") ?? "" },
    caption: { default: "", parseHTML: (el: HTMLElement) => el.querySelector("figcaption")?.textContent ?? "" },
  }),
  parseHTML: () => [{ tag: 'figure[data-block="image"]', priority: 100 }],
  renderHTML: ({ node }) => {
    const { asset, alt, caption } = node.attrs as { asset: string; alt: string; caption: string };
    const img = ["img", { src: `/api/ai-generator/media/${asset}/file/`, alt }];
    return ["figure", { "data-block": "image", "data-asset": asset, "data-alt": alt }, img, ...(caption ? [["figcaption", {}, caption]] : [])];
  },
});

const links = Link.configure({
  openOnClick: false,
  autolink: false,
  HTMLAttributes: { rel: null, target: null, class: null },
});

export function extensionsFor(kind: SourceKind, nodes: string[], placeholder: string): AnyExtension[] {
  const has = (n: string) => nodes.includes(n);
  const common: AnyExtension[] = [
    StarterKit.configure({
      heading: { levels: kind === "ai" ? [2, 3, 4] : [1, 2, 3, 4, 5, 6] },
      code: has("code") ? {} : false,
      codeBlock: has("codeBlock") ? {} : false,
      horizontalRule: has("horizontalRule") ? {} : false,
      strike: has("strike") ? {} : false,
      // TipTap 3's kit brings these too: the link is Mantine's (configured below), underline is a restored page's
      // only, and a trailing paragraph would add an empty <p> to every page that ends with something else.
      link: false,
      underline: false,
      trailingNode: false,
    }),
    links,
    Placeholder.configure({ placeholder }),
  ];
  if (kind === "ai") return [...common, Faq, Tabs, Navigation, LinkBlock, IconBlock, Callout, Cta, Section, ImageBlock, ButtonBlock, CardBlock, DividerBlock, AiTable, TableRow, TableHeader, TableCell];
  return [
    ...common,
    KeepAttributes,
    Underline,
    Subscript,
    Superscript,
    PageImage,
    Table.configure({ resizable: false }),
    TableRow,
    TableHeader,
    TableCell,
  ];
}
