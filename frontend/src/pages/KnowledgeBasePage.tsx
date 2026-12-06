import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { GitBranch, MessageCircleQuestion, RefreshCw, Search, Trash2, Upload } from "lucide-react";
import { type FormEvent, useState } from "react";

import { keys, knowledge } from "@/api/endpoints";
import type { AskResponse, KnowledgeDocument, SearchHit, SourceType } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  EmptyState,
  Field,
  InlineError,
  Input,
  PageHeader,
  Pagination,
  QueryView,
  Select,
  Skeleton,
  StatusText,
  Table,
  Tabs,
  Td,
  Th,
} from "@/components/ui";
import { formatBytes, timeAgo } from "@/lib/format";
import { documentTitle } from "@/lib/narrative";
import { P } from "@/lib/permissions";
import { type MessageKey, useI18n, useT } from "@/i18n";

const SOURCE_TYPES: SourceType[] = ["runbook", "architecture", "markdown", "pdf", "text", "github", "incident"];
const LIMIT = 25;

function UploadDialog({ replace, onClose }: { replace?: KnowledgeDocument; onClose: () => void }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [form, setForm] = useState({ title: "", source_type: "", tags: "", services: "" });
  const mutation = useMutation({
    mutationFn: () => {
      const data = new FormData();
      data.append("file", file!);
      if (form.title) data.append("title", form.title);
      if (form.tags) data.append("tags", form.tags);
      if (form.services) data.append("services", form.services);
      if (!replace && form.source_type) data.append("source_type", form.source_type);
      return replace ? knowledge.replace(replace.id, data) : knowledge.upload(data);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["knowledge"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={replace ? t("kb.upload.replaceTitle", { title: replace.title }) : t("kb.upload.title")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!file} loading={mutation.isPending} onClick={() => mutation.mutate()}>
            {replace ? t("kb.upload.replace") : t("kb.upload.submit")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("kb.upload.file")} hint={t("kb.upload.fileHint")}>
          {(id) => (
            <input
              id={id}
              type="file"
              accept=".md,.markdown,.txt,.pdf,text/markdown,text/plain,application/pdf"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="block w-full text-sm text-muted file:mr-3 file:rounded-md file:border-0 file:bg-surface-3 file:px-3 file:py-1.5 file:text-fg"
            />
          )}
        </Field>
        <Field label={t("kb.upload.titleField")} hint={t("kb.upload.titleHint")}>
          {(id) => <Input id={id} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />}
        </Field>
        {!replace && (
          <Field label={t("kb.sourceType")} hint={t("kb.upload.sourceHint")}>
            {(id) => (
              <Select id={id} value={form.source_type} onChange={(e) => setForm({ ...form, source_type: e.target.value })}>
                <option value="">{t("kb.upload.detect")}</option>
                {SOURCE_TYPES.filter((s) => s !== "incident" && s !== "github").map((s) => <option key={s} value={s}>{s}</option>)}
              </Select>
            )}
          </Field>
        )}
        <div className="grid grid-cols-2 gap-3">
          <Field label={t("kb.upload.tags")} hint={t("common.commaSeparated")}>
            {(id) => <Input id={id} value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} />}
          </Field>
          <Field label={t("incidents.col.services")} hint={t("common.commaSeparated")}>
            {(id) => <Input id={id} value={form.services} onChange={(e) => setForm({ ...form, services: e.target.value })} />}
          </Field>
        </div>
        <InlineError error={mutation.error} />
      </div>
    </Dialog>
  );
}

function GithubDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [repo, setRepo] = useState("");
  const [prefix, setPrefix] = useState("docs/");
  const mutation = useMutation({
    mutationFn: () => knowledge.importGithub(repo.trim(), prefix),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["knowledge"] }),
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("kb.github.title")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.close")}</Button>
          <Button variant="primary" disabled={!/^[\w.-]+\/[\w.-]+$/.test(repo.trim())} loading={mutation.isPending} onClick={() => mutation.mutate()}>
            Import
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("kb.github.repo")} hint={t("kb.github.repoHint")}>
          {(id) => <Input id={id} placeholder="owner/repository" value={repo} onChange={(e) => setRepo(e.target.value)} />}
        </Field>
        <Field label={t("kb.github.prefix")}>
          {(id) => <Input id={id} value={prefix} onChange={(e) => setPrefix(e.target.value)} />}
        </Field>
        <InlineError error={mutation.error} />
        {mutation.data && <p className="text-sm text-ok">{t("kb.github.done", { n: mutation.data.length })}</p>}
      </div>
    </Dialog>
  );
}

function Documents() {
  const t = useT();
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [sourceType, setSourceType] = useState("");
  const [offset, setOffset] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [replacing, setReplacing] = useState<KnowledgeDocument | null>(null);
  const [deleting, setDeleting] = useState<KnowledgeDocument | null>(null);
  const [importing, setImporting] = useState(false);
  const query = { source_type: sourceType || undefined, limit: LIMIT, offset };
  const list = useQuery({ queryKey: keys.documents(query), queryFn: () => knowledge.list(query), placeholderData: keepPreviousData });
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["knowledge"] });
  const reindex = useMutation({ mutationFn: (id: string) => knowledge.reindex(id), onSettled: invalidate });
  const remove = useMutation({
    mutationFn: (id: string) => knowledge.remove(id),
    onSuccess: () => setDeleting(null),
    onSettled: invalidate,
  });
  const writable = can(P.knowledgeWrite);

  return (
    <Card>
      <CardHeader
        title={t("kb.documents")}
        description={t("kb.documents.description")}
        actions={
          <>
            <Select aria-label={t("kb.sourceType")} className="h-8 w-40 text-sm" value={sourceType} onChange={(e) => { setSourceType(e.target.value); setOffset(0); }}>
              <option value="">{t("kb.allSources")}</option>
              {SOURCE_TYPES.map((s) => <option key={s} value={s}>{s}</option>)}
            </Select>
            {writable && (
              <>
                <Button size="sm" icon={<GitBranch className="size-3.5" />} onClick={() => setImporting(true)}>{t("kb.github.button")}</Button>
                <Button size="sm" variant="primary" icon={<Upload className="size-3.5" />} onClick={() => setUploading(true)}>{t("kb.upload.button")}</Button>
              </>
            )}
          </>
        }
      />
      <InlineError error={reindex.error} />
      <QueryView query={list} skeleton={<Skeleton className="m-4 h-64" />}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title={t("kb.empty")} description={t("kb.emptyHint")} />
          ) : (
            <>
              <Table>
                <thead>
                  <tr><Th>{t("kb.col.title")}</Th><Th>{t("kb.col.source")}</Th><Th>{t("incidents.status")}</Th><Th>{t("kb.col.chunks")}</Th><Th>{t("kb.col.size")}</Th><Th>{t("kb.col.updated")}</Th><Th /></tr>
                </thead>
                <tbody>
                  {page.items.map((d) => (
                    <tr key={d.id}>
                      <Td className="max-w-sm">
                        <span className="line-clamp-1 text-sm">{documentTitle(d.title, t)}</span>
                        <span className="flex flex-wrap gap-1 pt-1">
                          {d.services.map((s) => <Badge key={s}>{s}</Badge>)}
                          {d.tags.slice(0, 4).map((t) => <Badge key={t}>{t}</Badge>)}
                        </span>
                      </Td>
                      <Td className="text-muted">{d.source_type}</Td>
                      <Td>
                        <StatusText tone={d.status === "indexed" ? "ok" : d.status === "failed" ? "bad" : "warn"} title={d.error ?? undefined}>{t(`kb.status.${d.status}` as MessageKey)}</StatusText>
                      </Td>
                      <Td className="tabular-nums">{d.chunk_count}</Td>
                      <Td className="whitespace-nowrap text-xs text-muted">{formatBytes(d.size_bytes)}</Td>
                      <Td className="whitespace-nowrap text-xs text-muted">v{d.version} · {timeAgo(d.updated_at)}</Td>
                      <Td>
                        {writable && (
                          <div className="flex justify-end gap-1">
                            {d.source_type !== "incident" && d.source_type !== "github" && (
                              <Button size="sm" variant="ghost" onClick={() => setReplacing(d)} aria-label={t("kb.replaceLabel", { title: d.title })}>{t("kb.replace")}</Button>
                            )}
                            <Button size="sm" variant="ghost" aria-label={t("kb.reindexLabel", { title: d.title })} loading={reindex.isPending && reindex.variables === d.id} onClick={() => reindex.mutate(d.id)}>
                              <RefreshCw className="size-3.5" />
                            </Button>
                            <Button size="sm" variant="ghost" aria-label={t("kb.deleteLabel", { title: d.title })} onClick={() => setDeleting(d)}>
                              <Trash2 className="size-3.5 text-bad" />
                            </Button>
                          </div>
                        )}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
              <Pagination total={page.total} limit={page.limit} offset={page.offset} onChange={setOffset} />
            </>
          )
        }
      </QueryView>
      {uploading && <UploadDialog onClose={() => setUploading(false)} />}
      {replacing && <UploadDialog replace={replacing} onClose={() => setReplacing(null)} />}
      {importing && <GithubDialog onClose={() => setImporting(false)} />}
      {deleting && (
        <Dialog
          open
          onClose={() => setDeleting(null)}
          title={t("kb.delete.title")}
          footer={
            <>
              <Button variant="ghost" onClick={() => setDeleting(null)}>{t("common.cancel")}</Button>
              <Button variant="danger" loading={remove.isPending} onClick={() => remove.mutate(deleting.id)}>{t("common.delete")}</Button>
            </>
          }
        >
          <p className="text-sm">{t("kb.delete.body", { title: deleting.title, n: deleting.chunk_count })}</p>
          <div className="mt-3"><InlineError error={remove.error} /></div>
        </Dialog>
      )}
    </Card>
  );
}

function Playground() {
  const { t, language } = useI18n();
  const [mode, setMode] = useState<"search" | "ask">("ask");
  const [text, setText] = useState("");
  const [sourceType, setSourceType] = useState("");
  const search = useMutation({ mutationFn: () => knowledge.search(text, { source_types: sourceType ? [sourceType] : [] }, 6) });
  const ask = useMutation({ mutationFn: () => knowledge.ask(text, language) });
  const active = mode === "search" ? search : ask;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (text.trim().length >= 3) active.mutate();
  }

  return (
    <Card>
      <CardHeader title={t("kb.playground")} description={t("kb.playground.description")} />
      <form onSubmit={submit} className="space-y-3 p-4">
        <Tabs<"search" | "ask"> value={mode} onChange={setMode} items={[{ value: "ask", label: t("kb.mode.ask") }, { value: "search", label: t("kb.mode.search") }]} />
        <div className="flex flex-wrap gap-2">
          <Input aria-label={t("kb.question")} className="min-w-64 flex-1" placeholder={mode === "ask" ? t("kb.question.placeholder") : t("kb.search.placeholder")} value={text} onChange={(e) => setText(e.target.value)} />
          {mode === "search" && (
            <Select aria-label={t("kb.sourceFilter")} className="w-40" value={sourceType} onChange={(e) => setSourceType(e.target.value)}>
              <option value="">{t("kb.allSources")}</option>
              {SOURCE_TYPES.map((s) => <option key={s} value={s}>{s}</option>)}
            </Select>
          )}
          <Button type="submit" variant="primary" loading={active.isPending} icon={mode === "ask" ? <MessageCircleQuestion className="size-4" /> : <Search className="size-4" />}>
            {mode === "ask" ? t("kb.ask") : t("kb.search")}
          </Button>
        </div>
        <InlineError error={active.error} />
      </form>
      {mode === "ask" && ask.data && <Answer answer={ask.data} />}
      {mode === "search" && search.data && <Hits hits={search.data} />}
    </Card>
  );
}

function Answer({ answer }: { answer: AskResponse }) {
  const t = useT();
  return (
    <div className="space-y-3 border-t border-border p-4">
      {answer.insufficient_context && <Badge tone="warn">{t("kb.insufficient")}</Badge>}
      <p className="whitespace-pre-wrap text-sm leading-relaxed">{answer.answer}</p>
      <ol className="space-y-1">
        {answer.citations.map((c) => (
          <li key={c.index} className="text-xs text-muted">
            [{c.index}] <span className="text-fg">{c.title}</span>
            {c.section ? ` — ${c.section}` : ""}{c.page ? ` (${t("kb.page", { n: c.page })})` : ""} · {t("kb.score", { n: c.score.toFixed(2) })}
          </li>
        ))}
      </ol>
    </div>
  );
}

function Hits({ hits }: { hits: SearchHit[] }) {
  const t = useT();
  if (!hits.length) return <EmptyState title={t("kb.noHits")} />;
  return (
    <ul className="divide-y divide-border/60 border-t border-border">
      {hits.map((h) => (
        <li key={`${h.citation.document_id}-${h.citation.index}`} className="space-y-1 px-4 py-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-medium text-fg">{h.citation.title}</span>
            {h.citation.section && <span className="text-muted">{h.citation.section}</span>}
            <Badge>{h.source_type}</Badge>
            <span className="ml-auto tabular-nums text-muted">{t("kb.score", { n: h.citation.score.toFixed(3) })}</span>
          </div>
          <p className="line-clamp-4 whitespace-pre-wrap font-mono text-[11px] text-muted">{h.text}</p>
        </li>
      ))}
    </ul>
  );
}

export default function KnowledgeBasePage() {
  const t = useT();
  return (
    <>
      <PageHeader title={t("kb.title")} description={t("kb.description")} />
      <div className="space-y-4">
        <Documents />
        <Playground />
      </div>
    </>
  );
}
