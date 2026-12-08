import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileArchive,
  FileText,
  Loader2,
  Sparkles,
  Users,
  MessageSquare,
  Upload,
  BookOpen,
} from 'lucide-react';

import { cn } from '@/lib/utils';
import { HowItWorksPanel } from '@/HowItWorks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';

type CR = {
  name: string;
  authors: string[];
  insertions: number;
  deletions: number;
  applied: number;
  unapplied: string[];
  comments: { author: string; text: string }[];
  changes: Change[];
  notes: string[];
};
type Conflict = {
  type: string;
  paragraph: string;
  first: { cr: string; author?: string; delete?: string; insert?: string };
  second: { cr: string; author?: string; delete?: string; insert?: string };
  resolution: string;
};
type Change = { duplicate_candidates?: number; target_rule?: string; target_section?: string; target_paragraph?: string; section_rule?: string; section?: string; cr: string; kind: 'ins' | 'del'; author: string; date: string; text: string; paragraph: string };
type AuthorSummary = { author: string; files: string[]; insertions: number; deletions: number };
type Added = {
  cr: string; kind: 'new_section' | 'extra_text'; heading: string | null;
  after: string | null; paragraphs: number; tables: number; number: string | null; method: string; author: string; text: string[];
};
type PlanError = { type: 'missing_parent' | 'blocked'; cr: string; missing: string[]; sections: string[]; message: string };
type PlanItem = {
  number: string; title: string; cr: string; author: string; position: string;
  parent: { number: string; source: string } | null; missing_parents: string[];
};
type OrderItem = { number: string; title: string; source: 'target' | 'new'; cr: string | null; author: string | null };
type Decision = { cr: string; kind: string; subject: string; decision: string; reason: string };
type NotVerbatim = { type: 'insertion' | 'deletion'; author: string; text: string; where: string };
type ToolFact = { cr: string; kind: string; detail: string };
type DiagramItem = { cr: string; type: string; recognised: boolean; where: string; parts: string[]; status: string; review: boolean; notes: string[] };
function saveFile(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

function draftBlob(b64: string): Blob {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
}

type AiDecision = {
  cr: string; kind?: string; raw_reply?: string; question: string; cr_section: string; cr_sentence: string;
  changes: { kind: string; text: string }[];
  options: { id: string; section: string; sentence: string }[];
  choice: string | null; reasoning: string; model: string; outcome: string;
};
type Ambiguous = {
  cr: string; cr_section: string; cr_sentence: string; rule: string; outcome: string;
  changes: { kind: string; text: string }[];
  candidates: { label: string; number: string; heading: string }[];
};
type Report = {
  ambiguous_sections?: Ambiguous[];
  ai_decisions?: AiDecision[];
  ai_use?: { used: boolean; count: number; statement: string };
  engine?: { version: string; loaded_at: string };
  diagrams: DiagramItem[];
  decisions: Decision[];
  verification: { checked_insertions: number; verbatim_insertions: number; checked_deletions: number; verbatim_deletions: number; not_verbatim: NotVerbatim[]; result_mismatches: { cr: string; paragraph: string; draft: string; cr_wording: string }[] };
  tool_added: { text: NotVerbatim[]; other: ToolFact[]; statement: string };
  final_order: OrderItem[][];
  section_plan: { sections: PlanItem[]; notes: string[]; errors: PlanError[]; warnings: string[] };
  added_sections: Added[];
  filename?: string;
  history_table?: { added: boolean; preview?: boolean; reason?: string; title?: string; version?: string; date?: string; additions?: string[]; target?: string };
  downloads?: { draft_base64: string; changes_csv: string; ai_decisions_csv: string };
  applied_to_draft: boolean;
  authors: AuthorSummary[];
  requests: CR[];
  conflicts: Conflict[];
  totals: { requests: number; applied: number; unapplied: number; conflicts: number };
};

function FileSlot(props: {
  label: string;
  hint: string;
  accept: string;
  icon: React.ReactNode;
  file: File | null;
  onPick: (f: File | null) => void;
}) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <button
      type="button"
      onClick={() => ref.current?.click()}
      className="flex w-full items-center gap-4 rounded-xl border border-dashed border-border bg-card p-5 text-left transition-colors hover:border-primary hover:bg-primary/5"
    >
      <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
        {props.icon}
      </span>
      <span className="min-w-0">
        <span className="block text-sm font-medium">{props.label}</span>
        <span className="block truncate text-sm text-muted-foreground">
          {props.file ? props.file.name : props.hint}
        </span>
      </span>
      <input
        ref={ref}
        type="file"
        accept={props.accept}
        className="hidden"
        onChange={(e) => props.onPick(e.target.files?.[0] ?? null)}
      />
    </button>
  );
}

const CLAUSE_RE = /^\s*((?:Annex\s+[A-Z]|[A-Z]?\d+)(?:\.\d+)*)(?=[\s.)]|$)/;
function clauseOf(c: Change): string {
  const m = CLAUSE_RE.exec(c.paragraph) ?? CLAUSE_RE.exec(c.text) ?? CLAUSE_RE.exec(c.section ?? '');
  return m ? m[1] : '';
}
function naturalCompare(a: string, b: string): number {
  if (!a && !b) return 0;
  if (!a) return 1;
  if (!b) return -1;
  const pa = a.split('.'), pb = b.split('.');
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = pa[i], y = pb[i];
    if (x === undefined) return -1;
    if (y === undefined) return 1;
    const nx = Number(x), ny = Number(y);
    const d = !isNaN(nx) && !isNaN(ny) ? nx - ny : x.localeCompare(y);
    if (d) return d;
  }
  return 0;
}
type Group = { clause: string; title: string; items: Change[] };
function groupBySection(changes: Change[]): Group[] {
  const map = new Map<string, Group>();
  for (const c of changes) {
    const clause = clauseOf(c);
    const g = map.get(clause) ?? { clause, title: '', items: [] };
    if (!g.title) g.title = (c.section ?? '').replace(CLAUSE_RE, '').trim();
    g.items.push(c);
    map.set(clause, g);
  }
  return [...map.values()].sort((a, b) => naturalCompare(a.clause, b.clause));
}
function AiCard({ a }: { a: AiDecision }) {
  const accepted = !!a.choice && a.choice !== 'NONE' && a.outcome.startsWith('Accepted');
  return (
    <div className="space-y-3 border-t border-border bg-accent/40 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-2 font-medium">
          <Sparkles className="h-4 w-4 text-primary" /> AI decision · {a.cr}{a.kind ? ` · ${a.kind}` : ''}
        </span>
        <Badge variant={accepted ? 'default' : 'outline'}>AI chose {a.choice ?? 'nothing valid'}</Badge>
      </div>
      <p className="text-muted-foreground">{a.question}</p>
      <div>
        <p className="text-xs font-medium uppercase text-muted-foreground">What it read from the CR{a.kind === 'diagram placement' ? ' (it cannot see the diagram, only these details)' : ''}</p>
        <p className="break-words">“{a.cr_sentence}”</p>
      </div>
      <div>
        <p className="text-xs font-medium uppercase text-muted-foreground">Options the AI could choose from</p>
        <ul className="space-y-1.5">
          {a.options.map((o) => {
            const chosen = o.id === a.choice;
            return (
              <li key={o.id} className={cn('break-words rounded-md border p-2', chosen ? 'border-primary bg-primary/10' : 'border-border bg-background')}>
                <div className="flex items-center gap-2">
                  <span className="font-semibold">{o.id}</span>
                  {o.section && <span className="text-muted-foreground">· {o.section}</span>}
                  {chosen && <Badge className="ml-auto">Chosen by AI</Badge>}
                </div>
                <p>{o.sentence}</p>
              </li>
            );
          })}
          <li className={cn('rounded-md border p-2', a.choice === 'NONE' ? 'border-primary bg-primary/10' : 'border-border bg-background')}>
            <div className="flex items-center gap-2">
              <span className="font-semibold">NONE</span>
              <span className="text-muted-foreground">· none of these fit</span>
              {a.choice === 'NONE' && <Badge className="ml-auto">Chosen by AI</Badge>}
            </div>
          </li>
        </ul>
      </div>
      <div>
        <p className="text-xs font-medium uppercase text-muted-foreground">Why</p>
        <p className="break-words">{a.reasoning || 'No reasoning returned.'}</p>
        <p className="mt-1 break-words text-muted-foreground">{a.outcome}{a.model ? ` (${a.model})` : ''}</p>
        {a.raw_reply && (
          <details className="mt-1">
            <summary className="cursor-pointer text-xs text-muted-foreground">Raw AI reply</summary>
            <pre className="mt-1 whitespace-pre-wrap break-words rounded-md bg-muted/50 p-2 text-xs">{a.raw_reply}</pre>
          </details>
        )}
      </div>
    </div>
  );
}

function SectionReview({ report }: { report: Report }) {
  const groups = groupBySection(report.requests.flatMap((r) => r.changes));
  const ai = report.ai_decisions ?? [];
  const clauseFrom = (t?: string) => (t ? (CLAUSE_RE.exec(t)?.[1] ?? '') : '');
  // 1) same CR + same change text; 2) clause of the paragraph the AI chose; 3) the CR's own section; 4) unnumbered.
  const attach = new Map<string, AiDecision[]>();
  const put = (clause: string, a: AiDecision) => attach.set(clause, [...(attach.get(clause) ?? []), a]);
  for (const a of ai) {
    const hit = groups.find((g) =>
      g.items.some((c) => c.cr === a.cr && (a.changes ?? []).some((x) => x.text && c.text && x.text.trim() === c.text.trim())));
    if (hit) { put(hit.clause, a); continue; }
    const chosen = a.options.find((o) => o.id === a.choice);
    put(clauseFrom(chosen?.section) || clauseFrom(a.cr_section) || '', a);
  }
  for (const clause of attach.keys()) {
    if (!groups.some((g) => g.clause === clause)) {
      const o = ai.find((a) => (attach.get(clause) ?? []).includes(a));
      groups.push({ clause, title: (o?.cr_section ?? '').replace(CLAUSE_RE, '').trim(), items: [] });
    }
  }
  const amb = new Map<string, Ambiguous[]>();
  for (const x of report.ambiguous_sections ?? []) {
    const clause = clauseFrom(x.cr_section);
    amb.set(clause, [...(amb.get(clause) ?? []), x]);
    if (!groups.some((g) => g.clause === clause)) groups.push({ clause, title: x.cr_section.replace(CLAUSE_RE, '').trim(), items: [] });
  }
  groups.sort((x, y) => naturalCompare(x.clause, y.clause));
  return (
    <Card>
      <CardHeader>
        <CardTitle>Review by section</CardTitle>
        <CardDescription>
          Every tracked change in clause-number order. Insertions are highlighted, deletions are red and struck through.
          {' '}{report.ai_use?.statement ?? 'No AI used on this occasion'}.
        </CardDescription>
        {ai.length > 0 && report.downloads && (
          <div className="pt-2">
            <Button variant="outline" size="sm" onClick={() => saveFile('ai-decisions.csv', new Blob(['\ufeff' + report.downloads!.ai_decisions_csv], { type: 'text/csv' }))}>
              <Download className="h-4 w-4" /> Download AI decisions (CSV)
            </Button>
          </div>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        {groups.map((g) => {
          const aiHere = attach.get(g.clause) ?? [];
          const ambHere = amb.get(g.clause) ?? [];
          return (
            <section key={g.clause || 'none'} className="overflow-hidden rounded-lg border border-border">
              <h3 className="flex flex-wrap items-baseline gap-3 border-b border-border bg-muted/50 px-4 py-2 text-base font-semibold">
                <span className="font-mono text-primary">{g.clause ? `Clause ${g.clause}` : 'Unnumbered text'}</span>
                {g.title && <span className="text-sm font-normal text-muted-foreground">{g.title}</span>}
                <span className="ml-auto flex gap-2">
                  {g.items.length > 0 && <Badge variant="secondary">{g.items.length} change{g.items.length === 1 ? '' : 's'}</Badge>}
                  {aiHere.length > 0 && <Badge>AI helped</Badge>}
                  {ambHere.length > 0 && <Badge variant="destructive">Section ambiguous</Badge>}
                </span>
              </h3>
              <ul className="divide-y divide-border">
                {g.items.map((c, i) => (
                  <li key={i} className="flex gap-3 px-4 py-2.5 text-sm">
                    <Badge variant={c.kind === 'ins' ? 'default' : 'destructive'} className="mt-0.5 h-5 shrink-0">
                      {c.kind === 'ins' ? 'Inserted' : 'Deleted'}
                    </Badge>
                    <div className="min-w-0 space-y-0.5">
                      <p className={cn('break-words rounded px-1.5 py-0.5', c.kind === 'ins' ? 'bg-primary/10' : 'bg-destructive/10 line-through')}>
                        {c.text}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        {c.author} · {c.cr}{c.date ? ` · ${new Date(c.date).toLocaleDateString()}` : ''}
                        {c.paragraph && !/^New /.test(c.paragraph) ? ` · in: “${c.paragraph}”` : c.paragraph ? ` · ${c.paragraph.toLowerCase()}` : ''}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        CR section: <span className="font-medium text-foreground">{c.section || '(none)'}</span>
                        {' · '}found by: <span className="font-medium text-foreground">{c.section_rule || 'no heading found before this change'}</span>
                      </p>
                      <p className="text-xs text-muted-foreground">
                        Target section: <span className="font-medium text-foreground">{c.target_section || '(new text, see Added sections)'}</span>
                        {' · '}located by: <span className="font-medium text-foreground">{c.target_rule || 'not recorded (new text is placed by section numbering)'}</span>
                      </p>
                      {(c.duplicate_candidates ?? 0) > 1 && (
                        <p className="flex items-center gap-1.5 text-xs font-medium text-destructive">
                          <AlertTriangle className="h-3.5 w-3.5" /> Possible duplicate: {c.duplicate_candidates} identical paragraphs matched, the first was used. Check this one.
                        </p>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
              {ambHere.map((x, i) => (
                <div key={i} className="space-y-2 border-t border-border bg-destructive/5 px-4 py-3 text-sm">
                  <p className="flex items-center gap-2 font-medium"><AlertTriangle className="h-4 w-4 text-destructive" /> Section ambiguous · {x.cr} · {x.rule}</p>
                  <p className="break-words">“{x.cr_sentence}”</p>
                  {x.changes.map((c, j) => <p key={j} className="break-words text-muted-foreground">{c.kind}: “{c.text}”</p>)}
                  <p className="text-xs font-medium uppercase text-muted-foreground">The CR says “{x.cr_section}”. Target headings it could mean:</p>
                  <ul className="space-y-1">
                    {x.candidates.map((c, j) => (
                      <li key={j} className="rounded-md border border-border bg-background p-2">
                        <span className="font-semibold">{c.label}</span> · {c.number ? `section ${c.number} · ` : ''}{c.heading}
                      </li>
                    ))}
                  </ul>
                  <p className="text-muted-foreground">{x.outcome}</p>
                </div>
              ))}
              {aiHere.map((a, i) => <AiCard key={i} a={a} />)}
            </section>
          );
        })}
        <HistorySection h={report.history_table} />
      </CardContent>
    </Card>
  );
}

function HistorySection({ h }: { h?: Report['history_table'] }) {
  if (!h) return null;
  return (
    <section className="overflow-hidden rounded-lg border border-border">
      <h3 className="flex flex-wrap items-baseline gap-3 border-b border-border bg-muted/50 px-4 py-2 text-base font-semibold">
        <span className="text-primary">{h.title ?? "Doc history - application of CR's"}</span>
        <span className="text-sm font-normal text-muted-foreground">Document Management annex</span>
        <span className="ml-auto"><Badge variant={h.added ? 'secondary' : 'destructive'}>{h.added ? (h.preview ? 'Will be added on apply' : 'Added to draft') : 'Not added'}</Badge></span>
      </h3>
      {h.added ? (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead className="bg-muted/50">
              <tr>{['Version', 'Date', 'Additions', 'Target'].map((c) => <th key={c} className="border-b border-border px-4 py-2 font-medium">{c}</th>)}</tr>
            </thead>
            <tbody>
              <tr>
                <td className="px-4 py-2.5 align-top break-words">{h.version}</td>
                <td className="px-4 py-2.5 align-top">{h.date}</td>
                <td className="px-4 py-2.5 align-top">{(h.additions ?? []).map((a, i) => <div key={i} className="break-words">{a}</div>)}</td>
                <td className="px-4 py-2.5 align-top break-words">{h.target}</td>
              </tr>
            </tbody>
          </table>
        </div>
      ) : (
        <p className="px-4 py-3 text-sm text-muted-foreground">This table is not added: {h.reason ?? 'unknown reason'}.</p>
      )}
    </section>
  );
}

export default function App() {
  const [showHow, setShowHow] = useState(false);
  const [target, setTarget] = useState<File | null>(null);
  const [zip, setZip] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState<'preview' | 'apply' | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const resultRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!busy) return;
    setElapsed(0);
    const t = setInterval(() => setElapsed((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [busy]);
  const [error, setError] = useState<string | null>(null);
  const [aiCheck, setAiCheck] = useState<{ ok: boolean; model: string; latency_ms?: number; error?: string } | 'running' | null>(null);

  async function checkAi() {
    setAiCheck('running');
    try {
      const res = await fetch('/api/ai-check', { method: 'POST' });
      setAiCheck(await res.json());
    } catch {
      setAiCheck({ ok: false, model: 'GPT-4.1', error: 'Could not reach the server' });
    }
  }
  const [report, setReport] = useState<Report | null>(null);
  const planErrors = report?.section_plan?.errors ?? [];
  async function run(apply: boolean) {
    if (!target || !zip) return;
    setBusy(true);
    setPhase(apply ? 'apply' : 'preview');
    setError(null);
    setReport(null);
    const send = async (doApply: boolean) => {
      const fd = new FormData();
      fd.append('target', target);
      fd.append('requests_zip', zip);
      fd.append('apply', String(doApply));
      const r = await fetch('/api/merge', { method: 'POST', body: fd });
      const body = await r.json().catch(() => ({}));
      return { r, body };
    };
    try {
      const { r, body } = await send(apply);
      if (!r.ok) throw new Error(typeof body.detail === 'string' ? body.detail : `The server returned ${r.status} ${r.statusText}`);
      setReport(body);
      setTimeout(() => resultRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 100);
    } catch (e) {
      setError(e instanceof Error ? `Could not ${apply ? 'apply the changes' : 'review the changes'}: ${e.message}` : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="relative min-h-screen overflow-hidden bg-background">
      <div
        aria-hidden
        className="pointer-events-none absolute -top-32 left-1/2 -z-10 h-[420px] w-[840px] -translate-x-1/2 rounded-full bg-primary/20 blur-3xl"
      />
      <HowItWorksPanel open={showHow} onClose={() => setShowHow(false)} />
      <main className="container mx-auto max-w-4xl space-y-10 px-6 py-16 animate-fade-in">
        <header className="space-y-4">
          <div className="flex items-center justify-between gap-4">
            <Badge variant="secondary" className="gap-1.5">
              <FileText className="h-3 w-3" /> Change Merger AI
            </Badge>
          </div>
          <h1>This tool uses AI to merge CR's into a draft where required</h1>
          <p className="max-w-2xl text-lg text-muted-foreground">
            1) Upload a target document (the standard to update)<br/>
            2) Upload a zip archive of CR's<br/>
            3) Click 'Review Changes' and read the suggested changes<br/>
            4) Click 'Apply changes & create draft' to create a new draft with the changes.<br/><br/>
            Might be an idea to click 'check AI connection' below before starting to ensure it's all working.
          </p>
        </header>

        <p className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
          <Button variant="outline" size="sm" onClick={() => setShowHow(true)}>
            <BookOpen className="mr-2 h-4 w-4" /> How it works
          </Button>
          explains everything!
        </p>

        <Card>
          <CardHeader>
            <CardTitle>Inputs</CardTitle>
            <CardDescription>
              
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <FileSlot
              label="Target document"
              hint="Choose a .docx file"
              accept=".docx"
              icon={<FileText className="h-5 w-5" />}
              file={target}
              onPick={setTarget}
            />
            <FileSlot
              label="Change requests"
              hint="Choose a .zip of .docx files"
              accept=".zip"
              icon={<FileArchive className="h-5 w-5" />}
              file={zip}
              onPick={setZip}
            />
            <div className="flex flex-wrap gap-3">
              <Button onClick={() => run(false)} disabled={!target || !zip || busy} size="lg" variant="outline">
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Users className="h-4 w-4" />}
                Review Changes
              </Button>
              <Button
                onClick={() => run(true)}
                disabled={!target || !zip || busy}
                size="lg"
              >
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                Apply changes &amp; create draft
              </Button>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border border-dashed border-border p-3 text-sm text-muted-foreground">
              <span>Sample files (rules and AI):</span>
              <a className="inline-flex items-center gap-1 font-medium text-primary hover:underline" href="/test-files/sample-target.docx" download>
                <Download className="h-4 w-4" /> Target (.docx)
              </a>
              <a className="inline-flex items-center gap-1 font-medium text-primary hover:underline" href="/test-files/sample-change-requests.zip" download>
                <Download className="h-4 w-4" /> Change requests (.zip)
              </a>
              <a className="inline-flex items-center gap-1 font-medium text-primary hover:underline" href="/test-files/CR-template.docx" download>
                <Download className="h-4 w-4" /> CR template (.docx)
              </a>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <Button variant="ghost" size="sm" onClick={checkAi} disabled={aiCheck === 'running'}>
                {aiCheck === 'running' ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                Check AI connection
              </Button>
              {aiCheck && aiCheck !== 'running' && (
                <span className={aiCheck.ok ? 'text-foreground' : 'text-destructive'} role="status">
                  {aiCheck.ok
                    ? `Connected: ${aiCheck.model}, replied in ${((aiCheck.latency_ms ?? 0) / 1000).toFixed(1)}s`
                    : `Not working (${aiCheck.model}): ${aiCheck.error}`}
                </span>
              )}
            </div>
            {busy && (
              <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
                <Loader2 className="h-4 w-4 animate-spin" />
                {phase === 'apply' ? 'Applying changes and building the draft' : 'Reviewing changes'}… {elapsed}s
                {phase === 'apply' && elapsed > 10 ? ' (AI checks can take a little longer)' : ''}
              </p>
            )}
            {!busy && !error && report && phase === 'apply' && report.downloads && (
              <p className="flex items-center gap-2 text-sm font-medium text-primary">
                Draft created — results and downloads are below.
              </p>
            )}
            {error && (
              <p className="flex items-center gap-2 text-sm font-medium text-destructive">
                <AlertTriangle className="h-4 w-4" /> {error}
              </p>
            )}
          </CardContent>
        </Card>

        <div ref={resultRef} />
        {report && (
          <section className="space-y-6 animate-fade-in">
            {report.engine && (
              <p className="text-xs text-muted-foreground">
                Merge engine <code className="rounded bg-muted px-1.5 py-0.5">{report.engine.version}</code>, loaded {report.engine.loaded_at.replace('T', ' ').replace('+00:00', ' UTC')}.
                If you changed the code and this didn't change, the server is still running the old version.
              </p>
            )}
            {planErrors.length > 0 && (
              <Card className="border-destructive/60">
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-destructive">
                    <AlertTriangle className="h-5 w-5" /> Structural errors: missing parent sections
                  </CardTitle>
                  <CardDescription>
                    A new section can only be added if every section above it exists in the target or is created by a
                    change request. These sections are left out of the draft; everything else is still applied, and you can create the draft at any time.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {planErrors.map((e, i) => (
                    <div key={i} className="rounded-lg border border-destructive/40 bg-destructive/5 p-4 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="secondary">{e.cr}</Badge>
                        <span className="text-muted-foreground">
                          {e.type === 'missing_parent' ? 'Missing parent' : 'Depends on a section that cannot be placed'}:
                        </span>
                        {e.missing.map((m) => (
                          <Badge key={m} variant="destructive">{m}</Badge>
                        ))}
                      </div>
                      <p className="mt-2 text-muted-foreground">Affected child section{e.sections.length === 1 ? '' : 's'}:</p>
                      <ul className="mt-1 list-disc space-y-0.5 pl-5">
                        {e.sections.map((x, j) => (
                          <li key={j}>{x}</li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </CardContent>
              </Card>
            )}
            {report.section_plan.warnings.length > 0 && (
              <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                {report.section_plan.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            )}

            {report.applied_to_draft && (
            <Card className="border-primary/40">
              <CardContent className="flex flex-wrap items-center justify-between gap-4 p-6">
                <div className="flex items-center gap-3">
                  <CheckCircle2 className="h-6 w-6 text-primary" />
                  <div>
                    <p className="font-semibold">Draft ready: {report.filename}</p>
                    <p className="text-sm text-muted-foreground">
                      {report.totals.applied} changes applied from {report.totals.requests} requests ·{' '}
                      {report.totals.conflicts} conflicts · {report.totals.unapplied} not applied
                    </p>
                  </div>
                </div>
                <Button onClick={() => saveFile(report.filename ?? 'merged_draft.docx', draftBlob(report.downloads?.draft_base64 ?? ''))}>
                  <Download className="h-4 w-4" /> Download draft
                </Button>
              </CardContent>
            </Card>
            )}

            <SectionReview report={report} />


            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Users className="h-5 w-5 text-primary" /> Who submitted what
                </CardTitle>
                <CardDescription>
                  {report.applied_to_draft
                    ? 'These authors are credited on the tracked changes in the draft.'
                    : 'Preview only — nothing has been applied yet. Check the changes, then apply.'}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {report.authors.length === 0 && (
                  <p className="text-sm text-muted-foreground">No tracked changes found in the change requests.</p>
                )}
                {report.authors.map((a) => (
                  <details key={a.author} className="rounded-lg border border-border p-4 text-sm">
                    <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">{a.author}</span>
                      <span className="flex flex-wrap gap-2">
                        {a.files.map((f) => (
                          <Badge key={f} variant="outline">{f}</Badge>
                        ))}
                        <Badge variant="secondary">{a.insertions} insertions</Badge>
                        <Badge variant="secondary">{a.deletions} deletions</Badge>
                      </span>
                    </summary>
                    <ul className="mt-3 space-y-1.5">
                      {report.requests
                        .flatMap((r) => r.changes)
                        .filter((c) => c.author === a.author)
                        .map((c, i) => (
                          <li key={i} className="flex gap-2">
                            <Badge variant={c.kind === 'ins' ? 'default' : 'destructive'} className="shrink-0">
                              {c.kind === 'ins' ? 'Insert' : 'Delete'}
                            </Badge>
                            <span className="min-w-0 break-words">
                              “{c.text}” <span className="text-muted-foreground">· {c.cr}{c.date ? ` · ${new Date(c.date).toLocaleDateString()}` : ''}</span>
                            </span>
                          </li>
                        ))}
                    </ul>
                  </details>
                ))}
                {report.applied_to_draft && report.downloads && (
                  <Button variant="outline" size="sm" onClick={() => saveFile('change-authors.csv', new Blob(['\ufeff' + report.downloads!.changes_csv], { type: 'text/csv' }))}>
                    <Download className="h-4 w-4" /> Download author log (CSV)
                  </Button>
                )}
              </CardContent>
            </Card>

            {report.conflicts.length > 0 && (
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <AlertTriangle className="h-5 w-5 text-destructive" /> Conflicts and overlaps
                  </CardTitle>
                  <CardDescription>Review these in the draft.</CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  {report.conflicts.map((c, i) => (
                    <div key={i} className="rounded-lg border border-border p-4 text-sm">
                      <div className="mb-2 flex items-center gap-2">
                        <Badge variant={c.type === 'overlap' ? 'destructive' : 'secondary'}>{c.type}</Badge>
                        <span className="text-muted-foreground">“{c.paragraph}”</span>
                      </div>
                      <p>
                        <b>{c.first.cr}</b> ({c.first.author}): {c.first.delete ? `delete “${c.first.delete}” ` : ''}
                        {c.first.insert ? `insert “${c.first.insert}”` : ''}
                      </p>
                      <p>
                        <b>{c.second.cr}</b> ({c.second.author}): {c.second.delete ? `delete “${c.second.delete}” ` : ''}
                        {c.second.insert ? `insert “${c.second.insert}”` : ''}
                      </p>
                      <p className="mt-2 text-muted-foreground">{c.resolution}</p>
                    </div>
                  ))}
                </CardContent>
              </Card>
            )}


            <details className="group rounded-lg border border-border" open={report.verification.not_verbatim.length > 0}>
              <summary className="cursor-pointer select-none px-4 py-3 text-sm font-medium">
                Show full detail: section order, plan, checks, diagrams, decisions and per-request results
              </summary>
              <div className="space-y-6 border-t border-border p-4">
            {report.final_order.length > 0 && (
              <Card>
                <CardHeader>
                  <CardTitle>Final order of new sections</CardTitle>
                  <CardDescription>
                    How the numbered sections from all change requests sit in the merged document, with the target
                    sections around them. New sections are sorted by number, so x.x.1 always follows x.x.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  {report.final_order.map((run, i) => (
                    <ol key={i} className="divide-y divide-border rounded-lg border border-border text-sm">
                      {run.map((m, j) => (
                        <li
                          key={j}
                          className={`flex flex-wrap items-center gap-2 px-3 py-2 ${m.source === 'new' ? 'bg-primary/10' : 'text-muted-foreground'}`}
                        >
                          <span className="w-16 shrink-0 font-mono text-xs">{m.number}</span>
                          <span className={m.source === 'new' ? 'font-medium text-foreground' : ''}>{m.title}</span>
                          {m.source === 'new' && (
                            <span className="ml-auto flex gap-2">
                              <Badge>new</Badge>
                              <Badge variant="outline">{m.author}</Badge>
                              <Badge variant="secondary">{m.cr}</Badge>
                            </span>
                          )}
                        </li>
                      ))}
                    </ol>
                  ))}
                </CardContent>
              </Card>
            )}

            {report.section_plan.sections.length > 0 && (
              <Card>
                <CardHeader>
                  <CardTitle>Section plan across all change requests</CardTitle>
                  <CardDescription>
                    Every CR's new sections, ordered by number and placed against the target and each other.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {report.section_plan.notes.length > 0 && (
                    <ul className="list-disc space-y-1 pl-5 text-sm text-destructive">
                      {report.section_plan.notes.map((n, i) => (
                        <li key={i}>{n}</li>
                      ))}
                    </ul>
                  )}
                  <ul className="divide-y divide-border rounded-lg border border-border text-sm">
                    {report.section_plan.sections.map((x, i) => (
                      <li key={i} className="flex flex-wrap items-center gap-2 p-3">
                        <Badge variant="outline">{x.number}</Badge>
                        <span className="font-medium">{x.title}</span>
                        <span className="text-muted-foreground">— {x.position}</span>
                        <span className="ml-auto flex gap-2">
                          {x.missing_parents.length > 0 && <Badge variant="destructive">missing {x.missing_parents.join(', ')}</Badge>}
                          <Badge variant="secondary">{x.cr}</Badge>
                        </span>
                      </li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
            )}

            {report.added_sections.length > 0 && (
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <FileText className="h-5 w-5 text-primary" /> New sections and text
                  </CardTitle>
                  <CardDescription>
                    {report.applied_to_draft ? 'Inserted' : 'Will be inserted'} as tracked changes under the author
                    shown, exactly as written in the change request, in the target's styles.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {report.added_sections.map((a, i) => (
                    <details key={i} open={i === 0} className="rounded-lg border border-border p-4 text-sm">
                      <summary className="flex cursor-pointer flex-wrap items-center gap-2">
                        <Badge variant={a.kind === 'new_section' ? 'default' : 'secondary'}>
                          {a.kind === 'new_section' ? 'New section' : 'Added text'}
                        </Badge>
                        <span className="font-medium">{a.heading ?? 'Text added to an existing section'}</span>
                        <span className="ml-auto flex flex-wrap gap-2">
                          <Badge variant="outline">{a.author}</Badge>
                          <Badge variant="secondary">
                            {a.paragraphs} paragraph{a.paragraphs === 1 ? '' : 's'}
                            {a.tables ? ` + ${a.tables} table${a.tables === 1 ? '' : 's'}` : ''}
                          </Badge>
                        </span>
                      </summary>
                      <p className="mt-3 text-muted-foreground">
                        {a.cr}
                        {a.after && <> · placed after “{a.after}” <span className="opacity-70">({a.method})</span></>}
                      </p>
                      <ul className="mt-2 space-y-1 border-l-2 border-primary/30 pl-4">
                        {a.text.map((t, j) => (
                          <li key={j} className={`break-words ${t.startsWith('[table') ? 'italic text-muted-foreground' : ''}`}>
                            {t}
                          </li>
                        ))}
                      </ul>
                    </details>
                  ))}
                </CardContent>
              </Card>
            )}


            <Card className={report.verification.not_verbatim.length ? 'border-destructive/60' : ''}>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  {report.verification.not_verbatim.length ? (
                    <AlertTriangle className="h-5 w-5 text-destructive" />
                  ) : (
                    <CheckCircle2 className="h-5 w-5 text-primary" />
                  )}
                  Text check: is everything from the change requests?
                </CardTitle>
                <CardDescription>
                  Every inserted piece of text is searched for, word for word, in the change requests, and every
                  deletion in the target.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4 text-sm">
                <p className={report.verification.not_verbatim.length ? 'font-medium text-destructive' : 'font-medium'}>
                  {report.tool_added.statement}
                </p>
                {report.verification.not_verbatim.length > 0 && (
                  <ul className="space-y-2">
                    {report.verification.not_verbatim.map((x, i) => (
                      <li key={i} className="rounded-lg border border-destructive/40 bg-destructive/5 p-3">
                        <Badge variant="destructive">{x.type} not found</Badge>{' '}
                        <span className="text-muted-foreground">{x.author} · near “{x.where}”</span>
                        <p className="mt-1 break-words">“{x.text}”</p>
                      </li>
                    ))}
                  </ul>
                )}
                {(report.verification.result_mismatches ?? []).length > 0 && (
                  <div>
                    <p className="mb-2 font-medium">Paragraphs that do not read exactly like the CR's final wording</p>
                    <ul className="space-y-2">
                      {report.verification.result_mismatches.map((x, i) => (
                        <li key={i} className="rounded-lg border border-border p-3">
                          <Badge variant="outline">{x.cr}</Badge>{' '}
                          <span className="text-muted-foreground">near “{x.paragraph}”</span>
                          <p className="mt-1 break-words"><b>Draft:</b> …{x.draft}…</p>
                          <p className="break-words"><b>CR:</b> …{x.cr_wording}…</p>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                <div>
                  <p className="mb-2 font-medium">Added by the tool, beyond the change requests</p>
                  <p className="mb-2 text-muted-foreground">
                    Formatting, structure and record-keeping only. None of it is wording.
                  </p>
                  {report.tool_added.other.length === 0 ? (
                    <p className="text-muted-foreground">Nothing.</p>
                  ) : (
                    <ul className="space-y-1.5">
                      {report.tool_added.other.map((f, i) => (
                        <li key={i} className="flex gap-2">
                          <Badge variant="outline" className="shrink-0">{f.kind}</Badge>
                          <span className="break-words">
                            {f.detail}
                            {f.cr && <span className="text-muted-foreground"> · {f.cr}</span>}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </CardContent>
            </Card>

            {(report.diagrams ?? []).length > 0 && (
              <Card className={report.diagrams.some((d) => d.review || d.status !== 'copied') ? 'border-destructive/60' : ''}>
                <CardHeader>
                  <CardTitle>Diagrams in the change requests</CardTitle>
                  <CardDescription>
                    Pictures, charts, shapes and objects are copied unchanged, with their supporting files. Anything the
                    tool does not recognise, or could not copy, is flagged for you to check.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 text-sm">
                  {report.diagrams.map((d, i) => (
                    <div key={i} className="rounded-lg border border-border p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={d.status === 'copied' ? 'secondary' : 'destructive'}>{d.status}</Badge>
                        <span className="font-medium">{d.type}</span>
                        {!d.recognised && <Badge variant="destructive">unrecognised type</Badge>}
                        {d.review && d.status === 'copied' && <Badge variant="outline">needs review</Badge>}
                        <Badge variant="outline" className="ml-auto">{d.cr}</Badge>
                      </div>
                      <p className="mt-1 text-muted-foreground">Near “{d.where}”</p>
                      {d.notes.map((n, j) => (
                        <p key={j} className="mt-1">{n}</p>
                      ))}
                    </div>
                  ))}
                </CardContent>
              </Card>
            )}


            <Card>
              <CardHeader>
                <CardTitle>Decisions and reasons</CardTitle>
                <CardDescription>
                  Each choice the tool made, and why. {report.decisions.length} recorded.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {Array.from(new Set(report.decisions.map((d) => d.cr))).map((cr) => {
                  const items = report.decisions.filter((d) => d.cr === cr);
                  return (
                    <details key={cr} className="rounded-lg border border-border p-4 text-sm">
                      <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2">
                        <span className="font-medium">{cr}</span>
                        <Badge variant="secondary">{items.length} decisions</Badge>
                      </summary>
                      <ul className="mt-3 max-h-96 space-y-2 overflow-y-auto pr-1">
                        {items.map((d, i) => (
                          <li key={i} className="rounded-md bg-muted/50 p-2.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge variant={d.decision.startsWith('Not') || d.decision === 'Skipped' ? 'destructive' : 'outline'}>{d.kind}</Badge>
                              <span className="font-medium break-words">{d.decision}</span>
                            </div>
                            <p className="mt-1 break-words text-muted-foreground">“{d.subject}”</p>
                            <p className="mt-0.5 break-words">{d.reason}</p>
                          </li>
                        ))}
                      </ul>
                    </details>
                  );
                })}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Per request</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                {report.requests.map((r) => (
                  <div key={r.name} className="rounded-lg border border-border p-4 text-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">{r.name}</span>
                      <span className="flex gap-2">
                        <Badge variant="secondary">{r.insertions} insertions</Badge>
                        <Badge variant="secondary">{r.deletions} deletions</Badge>
                        <Badge>{r.applied} {report.applied_to_draft ? "applied" : "ready to apply"}</Badge>
                      </span>
                    </div>
                    {r.authors.length > 0 && (
                      <p className="mt-1 text-muted-foreground">Authors: {r.authors.join(', ')}</p>
                    )}
                    {r.unapplied.length > 0 && (
                      <ul className="mt-3 list-disc space-y-1 pl-5 text-destructive">
                        {r.unapplied.map((u, i) => (
                          <li key={i}>{u}</li>
                        ))}
                      </ul>
                    )}
                    {r.notes?.length > 0 && (
                      <ul className="mt-3 list-disc space-y-1 pl-5 text-muted-foreground">
                        {r.notes.map((n, i) => (
                          <li key={i}>{n}</li>
                        ))}
                      </ul>
                    )}
                    {r.comments.length > 0 && (
                      <ul className="mt-3 space-y-1">
                        {r.comments.map((c, i) => (
                          <li key={i} className="flex gap-2 text-muted-foreground">
                            <MessageSquare className="mt-0.5 h-4 w-4 shrink-0" />
                            <span>
                              <b className="text-foreground">{c.author}:</b> {c.text}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                ))}
              </CardContent>
            </Card>
              </div>
            </details>
          </section>
        )}
      </main>
    </div>
  );
}
