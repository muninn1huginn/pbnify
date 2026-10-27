/** The Page Manager (apps/aigen/services/pages.py): the site's pages as a tree of routes (an article under its
 * category), found by title or address; a page made, copied, given another address, put in or out of the main menu,
 * archived and restored. Links inside the site follow a page that moves (and lead where the operator says when it
 * is archived); a live page's old address gets a draft redirect. Every change is in the site with the next release.
 * Those changes are the server's, on pages as saved: they wait while this page has unsaved changes. */
import { ActionIcon, Alert, Badge, Button, Checkbox, Group, Menu, Modal, ScrollArea, Select, Stack, Text, TextInput, Tooltip, UnstyledButton } from "@mantine/core";
import { IconDots, IconPlus, IconSearch, IconSparkles } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Loading } from "../../components/common";
import BatchAssistant from "./BatchAssistant";
import Templates, { useTemplates } from "./Templates";
import { type ManagedPage, visualApi } from "./api";

const TYPES: Record<string, string> = {
  custom: "A page of its own",
  article: "An article of a category",
  about: "About (in the footer)",
  contact: "Contact (in the footer)",
  legal: "Legal (in the footer)",
};
const SAVE_FIRST = "Save this page first: these changes are made on the pages as saved";
const notifyOk = (message: string) => notifications.show({ color: "teal", message, position: "bottom-right" });
const errorOf = (e: unknown) => (e instanceof Error ? e.message : String(e));

type Dialog = { kind: "new" } | { kind: "slug"; page: ManagedPage } | { kind: "archive"; page: ManagedPage } | { kind: "translate"; page: ManagedPage } | null;

/** The pages in route order: a category, then its articles (of its language); the rest by address. Archived pages
 * are listed apart. */
function ordered(pages: ManagedPage[]): { page: ManagedPage; depth: number }[] {
  const live = pages.filter((p) => !p.archived).sort((a, b) => a.path.localeCompare(b.path));
  const isArticleOf = (a: ManagedPage, c: ManagedPage) => a.page_type === "article" && a.category_id === c.category_id && a.locale === c.locale;
  const categories = live.filter((p) => p.page_type === "category");
  const out: { page: ManagedPage; depth: number }[] = [];
  for (const p of live) {
    if (categories.some((c) => isArticleOf(p, c))) continue; // listed under its category
    out.push({ page: p, depth: 0 });
    if (p.page_type === "category") for (const a of live.filter((a) => isArticleOf(a, p))) out.push({ page: a, depth: 1 });
  }
  return out;
}

export default function PageManager({ site, current, revision, dirty, onOpen }: { site: number; current: string; revision: number | undefined; dirty: boolean; onOpen: (path: string) => void }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["visual", site, "pages"], queryFn: () => visualApi.pages(site) });
  const templates = useTemplates(site);
  const [q, setQ] = useState("");
  const [dialog, setDialog] = useState<Dialog>(null);
  const [error, setError] = useState("");
  const [ticked, setTicked] = useState<string[]>([]); // pages for the assistant, in the order ticked
  const [batchOpen, setBatchOpen] = useState(false);
  const [form, setForm] = useState({ title: "", page_type: "custom", category_id: "", slug: "", in_menu: false, redirect_to: "", template: "", locales: [] as string[] });
  const translating = dialog?.kind === "translate" ? dialog.page : null;
  const estimate = useQuery({
    queryKey: ["visual", site, "translation-estimate", translating?.path, form.locales],
    queryFn: () => visualApi.translationEstimate(site, translating!.path, form.locales),
    enabled: !!translating && form.locales.length > 0,
  });
  const close = () => (setDialog(null), setError(""));
  /** The lists again; the page being edited too when the server may have changed it (its links rewritten). */
  const done = (message: string, open?: string, pageChanged = false) => {
    qc.invalidateQueries({ queryKey: ["visual", site, "pages"] });
    qc.invalidateQueries({ queryKey: ["visual", site, "info"] });
    if (pageChanged) qc.invalidateQueries({ queryKey: ["visual", site, "page", current] });
    notifyOk(message);
    close();
    if (open) onOpen(open);
  };
  const create = useMutation({
    mutationFn: () =>
      visualApi.createPage(site, {
        title: form.title,
        page_type: form.page_type,
        category_id: form.category_id,
        slug: form.slug,
        in_menu: form.in_menu,
        template: form.template ? Number(form.template) : undefined,
        locales: form.template ? form.locales : [],
      }),
    onSuccess: (r) => done(r.translating?.length ? `A new draft page; its ${r.translating.join(", ")} version(s) are being translated` : "A new draft page: write it, then publish the site", r.path),
    onError: (e) => setError(errorOf(e)),
  });
  const action = useMutation({
    mutationFn: ({ page, kind, body }: { page: ManagedPage; kind: "duplicate" | "slug" | "menu" | "archive" | "restore" | "translate"; body?: Record<string, unknown> }) =>
      visualApi.pageAction(site, page.path, kind, body),
    onSuccess: (r, { page, kind }) => {
      const moved = r.moved ? Object.keys(r.moved).length : 0;
      const messages: Record<string, string> = {
        duplicate: "A copy, as a draft of its own",
        slug: `A new address${moved > 1 ? ` (${moved - 1} article(s) moved with it)` : ""}${r.pages_rewritten ? `; links on ${r.pages_rewritten} page(s) follow it` : ""}`,
        menu: "The main menu changed",
        archive: `Archived${r.pages_rewritten ? `; links on ${r.pages_rewritten} page(s) lead elsewhere now` : ""}${r.redirects?.length ? "; a draft redirect is in Redirects" : ""}`,
        restore: "Back, as it was",
        translate: "Being translated: each language's page appears when it is written and checked",
      };
      const followed = kind === "slug" && page.path === current ? r.path : kind === "duplicate" ? r.path : kind === "archive" && page.path === current ? "/" : undefined;
      done(messages[kind], followed, kind === "slug" || kind === "archive");
    },
    onError: (e) => (dialog ? setError(errorOf(e)) : notifications.show({ color: "red", title: "Error", message: errorOf(e), position: "bottom-right" })),
  });
  const rows = useMemo(() => ordered(list.data?.pages ?? []), [list.data]);
  if (!list.data) return <Loading />;
  const needle = q.trim().toLowerCase();
  const shown = needle ? rows.filter(({ page }) => page.title.toLowerCase().includes(needle) || page.path.toLowerCase().includes(needle)) : rows;
  const archived = list.data.pages.filter((p) => p.archived);
  const destinations = list.data.pages.filter((p) => !p.archived && p.path !== (dialog && "page" in dialog ? dialog.page.path : "")).map((p) => ({ value: p.path, label: `${p.title} · ${p.path}` }));

  const row = (p: ManagedPage, depth: number) => (
    <Group
      key={p.path}
      gap={2}
      wrap="nowrap"
      pl={6 + depth * 14}
      pr={2}
      py={3}
      data-testid={`page-${p.path}`}
      style={{ borderRadius: 4, background: p.path === current ? "var(--mantine-color-default-hover)" : undefined }}
    >
      {!p.archived && (
        <Checkbox
          size="xs"
          aria-label={`Ask about ${p.path}`}
          checked={ticked.includes(p.path)}
          onChange={(e) => {
            const on = e.currentTarget.checked;
            setTicked((t) => (on ? [...t, p.path] : t.filter((x) => x !== p.path)));
          }}
        />
      )}
      <UnstyledButton style={{ flex: 1, minWidth: 0 }} disabled={p.archived} onClick={() => p.path !== current && onOpen(p.path)}>
        <Text size="sm" truncate c={p.archived ? "dimmed" : undefined}>
          {p.title}
        </Text>
        <Group gap={4} wrap="nowrap">
          <Text size="xs" c="dimmed" truncate>
            {p.path}
          </Text>
          {!p.primary && (
            <Badge size="xs" variant="outline" color="gray">
              {p.locale}
            </Badge>
          )}
          {p.in_menu && (
            <Badge size="xs" variant="light">
              menu
            </Badge>
          )}
          {p.live && (
            <Badge size="xs" variant="light" color="teal">
              live
            </Badge>
          )}
          {!p.archived && p.status !== "published" && (
            <Badge size="xs" variant="light" color="yellow">
              {p.status}
            </Badge>
          )}
          {!!p.broken_links.length && (
            <Tooltip label={`Links to no page: ${p.broken_links.join(", ")}`}>
              <Badge size="xs" color="red" variant="light">
                {p.broken_links.length} broken
              </Badge>
            </Tooltip>
          )}
        </Group>
      </UnstyledButton>
      <Menu withinPortal position="right-start">
        <Menu.Target>
          <ActionIcon size="sm" variant="subtle" color="gray" aria-label={`${p.title} page actions`}>
            <IconDots size={14} />
          </ActionIcon>
        </Menu.Target>
        <Menu.Dropdown>
          {p.archived ? (
            <Menu.Item disabled={dirty} onClick={() => action.mutate({ page: p, kind: "restore" })}>
              Restore
            </Menu.Item>
          ) : (
            <>
              {dirty && <Menu.Label>{SAVE_FIRST}</Menu.Label>}
              <Menu.Item disabled={dirty || p.page_type === "home"} onClick={() => (setForm((f) => ({ ...f, slug: p.slug })), setDialog({ kind: "slug", page: p }))}>
                Address…
              </Menu.Item>
              <Menu.Item disabled={dirty || ["home", "category"].includes(p.page_type)} onClick={() => action.mutate({ page: p, kind: "duplicate" })}>
                Duplicate
              </Menu.Item>
              {p.primary && !!p.untranslated.length && (
                <Menu.Item disabled={dirty || p.status === "planned"} onClick={() => (setForm((f) => ({ ...f, locales: [...p.untranslated] })), setDialog({ kind: "translate", page: p }))}>
                  Translate into {p.untranslated.join(", ")}…
                </Menu.Item>
              )}
              <Menu.Item disabled={dirty} onClick={() => action.mutate({ page: p, kind: "menu", body: { on: !p.in_menu } })}>
                {p.in_menu ? "Out of the main menu" : "In the main menu"}
              </Menu.Item>
              <Menu.Item color="red" disabled={dirty || p.page_type === "home"} onClick={() => (setForm((f) => ({ ...f, redirect_to: "" })), setDialog({ kind: "archive", page: p }))}>
                Archive…
              </Menu.Item>
            </>
          )}
        </Menu.Dropdown>
      </Menu>
    </Group>
  );

  const page = dialog && "page" in dialog ? dialog.page : null;
  return (
    <ScrollArea h="100%" p={6}>
      <Stack gap={6}>
        <Group gap={4} wrap="nowrap">
          <TextInput size="xs" style={{ flex: 1 }} leftSection={<IconSearch size={12} />} placeholder="Find a page" aria-label="Find a page" value={q} onChange={(e) => setQ(e.currentTarget.value)} />
          <Tooltip label={dirty ? SAVE_FIRST : "A new page"}>
            <Button
              size="xs"
              leftSection={<IconPlus size={12} />}
              disabled={dirty}
              onClick={() => (setForm({ title: "", page_type: "custom", category_id: list.data.categories[0]?.id ?? "", slug: "", in_menu: false, redirect_to: "", template: "", locales: [] }), setDialog({ kind: "new" }))}
            >
              New
            </Button>
          </Tooltip>
        </Group>
        {!!ticked.length && (
          <Tooltip label={dirty ? SAVE_FIRST : "One request, a proposal per page: nothing changes until you apply one"}>
            <Button size="xs" variant="light" leftSection={<IconSparkles size={14} />} disabled={dirty} onClick={() => setBatchOpen(true)}>
              Ask the assistant about {ticked.length} page(s)…
            </Button>
          </Tooltip>
        )}
        <Stack gap={0}>{shown.map(({ page: p, depth }) => row(p, depth))}</Stack>
        {!!archived.length && (
          <Stack gap={0} mt="sm">
            <Text size="xs" fw={600} c="dimmed" px={6}>
              Archived (out of the site; their revisions kept)
            </Text>
            {archived.map((p) => row(p, 0))}
          </Stack>
        )}
        <Templates site={site} path={current} revision={revision} dirty={dirty} />
      </Stack>

      <BatchAssistant
        site={site}
        paths={ticked}
        opened={batchOpen}
        onClose={() => setBatchOpen(false)}
        onApplied={() => {
          qc.invalidateQueries({ queryKey: ["visual", site, "pages"] });
          qc.invalidateQueries({ queryKey: ["visual", site, "page", current] }); // the page open may be one of them
        }}
      />
      <Modal opened={dialog?.kind === "new"} onClose={close} title="New page" zIndex={400}>
        <Stack gap="xs">
          <TextInput label="Title" data-autofocus value={form.title} onChange={(e) => setForm({ ...form, title: e.currentTarget.value })} />
          <Select
            label="What it is"
            data={list.data.types.map((t) => ({ value: t, label: TYPES[t] ?? t }))}
            value={form.page_type}
            allowDeselect={false}
            onChange={(v) => v && setForm({ ...form, page_type: v })}
            comboboxProps={{ zIndex: 500 }}
          />
          {form.page_type === "article" && (
            <Select
              label="Category"
              data={list.data.categories.map((c) => ({ value: c.id, label: c.title }))}
              value={form.category_id}
              allowDeselect={false}
              onChange={(v) => v && setForm({ ...form, category_id: v })}
              comboboxProps={{ zIndex: 500 }}
            />
          )}
          <TextInput
            label="Address (optional)"
            description="Latin letters, digits, hyphens; from the title when empty"
            placeholder="our-services"
            value={form.slug}
            onChange={(e) => setForm({ ...form, slug: e.currentTarget.value })}
          />
          {!!templates.data?.templates.length && (
            <Select
              label="Start from"
              placeholder="A paragraph to write over"
              data={templates.data.templates.map((t) => ({ value: String(t.id), label: `${t.name} (${t.blocks} block(s))` }))}
              value={form.template || null}
              clearable
              onChange={(v) => setForm({ ...form, template: v ?? "" })}
              comboboxProps={{ zIndex: 500 }}
            />
          )}
          <Checkbox label="In the main menu" checked={form.in_menu} onChange={(e) => setForm({ ...form, in_menu: e.currentTarget.checked })} />
          {list.data.locales.length > 1 && (
            <Checkbox.Group
              label="Also in"
              description={form.template ? "Translated from the template's text at once (its layout kept); paid as Claude's work" : "Start from a template to translate at once; a page to write is translated later, from its menu"}
              value={form.template ? form.locales : []}
              onChange={(v) => setForm({ ...form, locales: v })}
            >
              <Group gap="xs" mt={4}>
                {list.data.locales
                  .filter((l) => l !== list.data.primary)
                  .map((l) => (
                    <Checkbox key={l} value={l} label={l} disabled={!form.template} />
                  ))}
              </Group>
            </Checkbox.Group>
          )}
          <Text size="xs" c="dimmed">
            Made in the site&apos;s main language ({list.data.primary}), as a draft; it is in the site with the next release.
          </Text>
          {error && (
            <Alert color="red" variant="light" p={6}>
              <Text size="xs">{error}</Text>
            </Alert>
          )}
          <Button size="xs" disabled={!form.title.trim()} loading={create.isPending} onClick={() => create.mutate()}>
            Create
          </Button>
        </Stack>
      </Modal>

      <Modal opened={dialog?.kind === "translate"} onClose={close} title={`Translate «${translating?.title}»`} zIndex={400}>
        {translating && (
          <Stack gap="xs">
            <Checkbox.Group label="Into" value={form.locales} onChange={(v) => setForm({ ...form, locales: v })}>
              <Group gap="xs" mt={4}>
                {translating.untranslated.map((l) => (
                  <Checkbox key={l} value={l} label={l} />
                ))}
              </Group>
            </Checkbox.Group>
            <Text size="xs" c="dimmed">
              From the page as saved. A page made in the editor keeps its layout, only its texts are translated; each language&apos;s page is checked like any and goes live with the next release.
            </Text>
            {estimate.data && (
              <Text size="sm">
                About ${estimate.data.usd}
                {estimate.data.problems.length ? "" : " (an estimate)"}
              </Text>
            )}
            {(error || !!estimate.data?.problems.length) && (
              <Alert color="red" variant="light" p={6}>
                <Text size="xs">{error || estimate.data?.problems.join("; ")}</Text>
              </Alert>
            )}
            <Button
              size="xs"
              loading={action.isPending}
              disabled={!form.locales.length || !estimate.data || !!estimate.data.problems.length}
              onClick={() => action.mutate({ page: translating, kind: "translate", body: { locales: form.locales } })}
            >
              Translate
            </Button>
          </Stack>
        )}
      </Modal>

      <Modal opened={dialog?.kind === "slug"} onClose={close} title={`Address of «${page?.title}»`} zIndex={400}>
        {page && (
          <Stack gap="xs">
            <TextInput label="Address" leftSection={<Text size="xs">/</Text>} value={form.slug} onChange={(e) => setForm({ ...form, slug: e.currentTarget.value })} data-autofocus />
            {page.page_type === "category" && <Text size="xs">Its articles move with it.</Text>}
            <Text size="xs" c="dimmed">
              {page.linked_from.length ? `Links on ${page.linked_from.length} page(s) follow it: ${page.linked_from.join(", ")}.` : "No page of the site links to it."}{" "}
              {page.live ? "It is live: the old address → the new one is proposed as a redirect when the release goes live." : ""}
            </Text>
            {error && (
              <Alert color="red" variant="light" p={6}>
                <Text size="xs">{error}</Text>
              </Alert>
            )}
            <Button size="xs" loading={action.isPending} disabled={!form.slug.trim() || form.slug === page.slug} onClick={() => action.mutate({ page, kind: "slug", body: { slug: form.slug } })}>
              Change the address
            </Button>
          </Stack>
        )}
      </Modal>

      <Modal opened={dialog?.kind === "archive"} onClose={close} title={`Archive «${page?.title}»`} zIndex={400}>
        {page && (
          <Stack gap="xs">
            <Text size="sm">Out of the site (every language of it) from the next release; its revisions are kept and it can be restored.</Text>
            {(page.linked_from.length > 0 || page.live) && (
              <Select
                label={page.linked_from.length ? `Links on ${page.linked_from.length} page(s) lead to it: where should they lead?` : "Where should its visitors go?"}
                description={page.live ? "It is live: a draft redirect from its address is made there too (deployed in Redirects)" : undefined}
                data={destinations}
                searchable
                value={form.redirect_to || null}
                onChange={(v) => setForm({ ...form, redirect_to: v ?? "" })}
                comboboxProps={{ zIndex: 500 }}
              />
            )}
            {error && (
              <Alert color="red" variant="light" p={6}>
                <Text size="xs">{error}</Text>
              </Alert>
            )}
            <Button
              size="xs"
              color="red"
              loading={action.isPending}
              disabled={page.linked_from.length > 0 && !form.redirect_to}
              onClick={() => action.mutate({ page, kind: "archive", body: { redirect_to: form.redirect_to } })}
            >
              Archive
            </Button>
          </Stack>
        )}
      </Modal>
    </ScrollArea>
  );
}
