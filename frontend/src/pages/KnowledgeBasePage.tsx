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
  Table,
  Tabs,
  Td,
  Th,
} from "@/components/ui";
import { formatBytes, timeAgo } from "@/lib/format";
import { P } from "@/lib/permissions";

const SOURCE_TYPES: SourceType[] = ["runbook", "architecture", "markdown", "pdf", "text", "github", "incident"];
const LIMIT = 25;

function UploadDialog({ replace, onClose }: { replace?: KnowledgeDocument; onClose: () => void }) {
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
      title={replace ? `Replace “${replace.title}”` : "Upload a document"}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!file} loading={mutation.isPending} onClick={() => mutation.mutate()}>
            {replace ? "Replace and re-index" : "Upload and index"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="File" hint="Markdown, plain text or PDF, up to the configured size limit">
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
        <Field label="Title" hint="Defaults to the first heading or the file name">
          {(id) => <Input id={id} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />}
        </Field>
        {!replace && (
          <Field label="Source type" hint="Detected from the file when left empty">
            {(id) => (
              <Select id={id} value={form.source_type} onChange={(e) => setForm({ ...form, source_type: e.target.value })}>
                <option value="">Detect automatically</option>
                {SOURCE_TYPES.filter((s) => s !== "incident" && s !== "github").map((s) => <option key={s} value={s}>{s}</option>)}
              </Select>
            )}
          </Field>
        )}
        <div className="grid grid-cols-2 gap-3">
          <Field label="Tags" hint="Comma-separated">
            {(id) => <Input id={id} value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} />}
          </Field>
          <Field label="Services" hint="Comma-separated">
            {(id) => <Input id={id} value={form.services} onChange={(e) => setForm({ ...form, services: e.target.value })} />}
          </Field>
        </div>
        <InlineError error={mutation.error} />
      </div>
    </Dialog>
  );
}

function GithubDialog({ onClose }: { onClose: () => void }) {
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
      title="Import documentation from GitHub"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Close</Button>
          <Button variant="primary" disabled={!/^[\w.-]+\/[\w.-]+$/.test(repo.trim())} loading={mutation.isPending} onClick={() => mutation.mutate()}>
            Import
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Repository" hint="owner/name; README.md and Markdown files under the prefix are imported">
          {(id) => <Input id={id} placeholder="owner/repository" value={repo} onChange={(e) => setRepo(e.target.value)} />}
        </Field>
        <Field label="Path prefix">
          {(id) => <Input id={id} value={prefix} onChange={(e) => setPrefix(e.target.value)} />}
        </Field>
        <InlineError error={mutation.error} />
        {mutation.data && <p className="text-xs text-ok">Imported or updated {mutation.data.length} document(s).</p>}
      </div>
    </Dialog>
  );
}

function Documents() {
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
        title="Documents"
        description="Indexed into Qdrant; the agent retrieves runbooks, architecture docs and past incidents from here"
        actions={
          <>
            <Select aria-label="Source type" className="h-8 w-40 text-xs" value={sourceType} onChange={(e) => { setSourceType(e.target.value); setOffset(0); }}>
              <option value="">All sources</option>
              {SOURCE_TYPES.map((s) => <option key={s} value={s}>{s}</option>)}
            </Select>
            {writable && (
              <>
                <Button size="sm" icon={<GitBranch className="size-3.5" />} onClick={() => setImporting(true)}>GitHub import</Button>
                <Button size="sm" variant="primary" icon={<Upload className="size-3.5" />} onClick={() => setUploading(true)}>Upload</Button>
              </>
            )}
          </>
        }
      />
      <InlineError error={reindex.error} />
      <QueryView query={list} skeleton={<Skeleton className="m-4 h-64" />}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title="No documents" description="Upload runbooks or import repository docs to ground the agent's answers." />
          ) : (
            <>
              <Table>
                <thead>
                  <tr><Th>Title</Th><Th>Source</Th><Th>Status</Th><Th>Chunks</Th><Th>Size</Th><Th>Updated</Th><Th /></tr>
                </thead>
                <tbody>
                  {page.items.map((d) => (
                    <tr key={d.id}>
                      <Td className="max-w-sm">
                        <span className="line-clamp-1 text-sm">{d.title}</span>
                        <span className="flex flex-wrap gap-1 pt-1">
                          {d.services.map((s) => <Badge key={s} tone="info">{s}</Badge>)}
                          {d.tags.slice(0, 4).map((t) => <Badge key={t}>{t}</Badge>)}
                        </span>
                      </Td>
                      <Td><Badge tone="accent">{d.source_type}</Badge></Td>
                      <Td>
                        <Badge tone={d.status === "indexed" ? "ok" : d.status === "failed" ? "bad" : "warn"} title={d.error ?? undefined}>{d.status}</Badge>
                      </Td>
                      <Td className="tabular-nums">{d.chunk_count}</Td>
                      <Td className="whitespace-nowrap text-xs text-muted">{formatBytes(d.size_bytes)}</Td>
                      <Td className="whitespace-nowrap text-xs text-muted">v{d.version} · {timeAgo(d.updated_at)}</Td>
                      <Td>
                        {writable && (
                          <div className="flex justify-end gap-1">
                            {d.source_type !== "incident" && d.source_type !== "github" && (
                              <Button size="sm" variant="ghost" onClick={() => setReplacing(d)} aria-label={`Replace ${d.title}`}>Replace</Button>
                            )}
                            <Button size="sm" variant="ghost" aria-label={`Re-index ${d.title}`} loading={reindex.isPending && reindex.variables === d.id} onClick={() => reindex.mutate(d.id)}>
                              <RefreshCw className="size-3.5" />
                            </Button>
                            <Button size="sm" variant="ghost" aria-label={`Delete ${d.title}`} onClick={() => setDeleting(d)}>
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
          title="Delete document"
          footer={
            <>
              <Button variant="ghost" onClick={() => setDeleting(null)}>Cancel</Button>
              <Button variant="danger" loading={remove.isPending} onClick={() => remove.mutate(deleting.id)}>Delete</Button>
            </>
          }
        >
          <p className="text-sm">“{deleting.title}” and its {deleting.chunk_count} vectors will be removed. This cannot be undone.</p>
          <div className="mt-3"><InlineError error={remove.error} /></div>
        </Dialog>
      )}
    </Card>
  );
}

function Playground() {
  const [mode, setMode] = useState<"search" | "ask">("ask");
  const [text, setText] = useState("");
  const [sourceType, setSourceType] = useState("");
  const search = useMutation({ mutationFn: () => knowledge.search(text, { source_types: sourceType ? [sourceType] : [] }, 6) });
  const ask = useMutation({ mutationFn: () => knowledge.ask(text) });
  const active = mode === "search" ? search : ask;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (text.trim().length >= 3) active.mutate();
  }

  return (
    <Card>
      <CardHeader title="Retrieval playground" description="Query the knowledge base the way the agent does" />
      <form onSubmit={submit} className="space-y-3 p-4">
        <Tabs<"search" | "ask"> value={mode} onChange={setMode} items={[{ value: "ask", label: "Ask (grounded answer)" }, { value: "search", label: "Similarity search" }]} />
        <div className="flex flex-wrap gap-2">
          <Input aria-label="Question" className="min-w-64 flex-1" placeholder={mode === "ask" ? "How do I recover from database connection failures?" : "connection refused"} value={text} onChange={(e) => setText(e.target.value)} />
          {mode === "search" && (
            <Select aria-label="Source filter" className="w-40" value={sourceType} onChange={(e) => setSourceType(e.target.value)}>
              <option value="">All sources</option>
              {SOURCE_TYPES.map((s) => <option key={s} value={s}>{s}</option>)}
            </Select>
          )}
          <Button type="submit" variant="primary" loading={active.isPending} icon={mode === "ask" ? <MessageCircleQuestion className="size-4" /> : <Search className="size-4" />}>
            {mode === "ask" ? "Ask" : "Search"}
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
  return (
    <div className="space-y-3 border-t border-border p-4">
      {answer.insufficient_context && <Badge tone="warn">The sources do not fully answer this</Badge>}
      <p className="whitespace-pre-wrap text-sm leading-relaxed">{answer.answer}</p>
      <ol className="space-y-1">
        {answer.citations.map((c) => (
          <li key={c.index} className="text-xs text-muted">
            [{c.index}] <span className="text-fg">{c.title}</span>
            {c.section ? ` — ${c.section}` : ""}{c.page ? ` (p. ${c.page})` : ""} · score {c.score.toFixed(2)}
          </li>
        ))}
      </ol>
    </div>
  );
}

function Hits({ hits }: { hits: SearchHit[] }) {
  if (!hits.length) return <EmptyState title="No matching chunks" />;
  return (
    <ul className="divide-y divide-border/60 border-t border-border">
      {hits.map((h) => (
        <li key={`${h.citation.document_id}-${h.citation.index}`} className="space-y-1 px-4 py-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-medium text-fg">{h.citation.title}</span>
            {h.citation.section && <span className="text-muted">{h.citation.section}</span>}
            <Badge tone="accent">{h.source_type}</Badge>
            <span className="ml-auto tabular-nums text-muted">score {h.citation.score.toFixed(3)}</span>
          </div>
          <p className="line-clamp-4 whitespace-pre-wrap font-mono text-[11px] text-muted">{h.text}</p>
        </li>
      ))}
    </ul>
  );
}

export default function KnowledgeBasePage() {
  return (
    <>
      <PageHeader title="Knowledge base" description="Runbooks, architecture documents, repository docs and resolved incidents used for retrieval." />
      <div className="space-y-4">
        <Documents />
        <Playground />
      </div>
    </>
  );
}
