import { useEffect } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ChevronRight, X } from 'lucide-react';

import { Button } from '@/components/ui/button';
// The single source of truth. Imported as raw text, never copied.
import doc from '../HOW_IT_WORKS.md?raw';

const mdComponents: Components = {
  h1: (p) => <h1 className="text-2xl font-semibold tracking-tight" {...p} />,
  h2: (p) => <h2 className="mt-10 border-b pb-2 text-xl font-semibold tracking-tight" {...p} />,
  h3: (p) => <h3 className="mt-6 text-base font-semibold" {...p} />,
  p: (p) => <p className="text-foreground/90" {...p} />,
  ul: (p) => <ul className="list-disc space-y-1 pl-6" {...p} />,
  ol: (p) => <ol className="list-decimal space-y-1 pl-6" {...p} />,
  a: (p) => <a className="text-primary underline underline-offset-2" {...p} />,
  hr: () => <hr className="my-8 border-border" />,
  blockquote: (p) => (
    <blockquote className="rounded-md border-l-4 border-primary/40 bg-primary/5 px-4 py-2 text-muted-foreground" {...p} />
  ),
  table: (p) => (
    <div className="overflow-x-auto rounded-lg border">
      <table className="w-full border-collapse text-left text-sm" {...p} />
    </div>
  ),
  thead: (p) => <thead className="bg-muted/60" {...p} />,
  th: (p) => <th className="border-b px-3 py-2 font-medium" {...p} />,
  td: (p) => <td className="border-b px-3 py-2 align-top" {...p} />,
  pre: (p) => (
    <pre className="overflow-x-auto rounded-lg border bg-muted/50 p-4 font-mono text-xs leading-snug" {...p} />
  ),
  code: (p) => <code className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em]" {...p} />,
};

type Block = { kind: 'md'; text: string } | { kind: 'details'; title: string; text: string };

// The file uses <details><summary> so it also collapses on GitHub. Split those blocks out
// and render each as a collapsible row; everything else is plain markdown.
function splitBlocks(src: string): Block[] {
  const re = /<details>\s*<summary>([\s\S]*?)<\/summary>([\s\S]*?)<\/details>/g;
  const blocks: Block[] = [];
  let last = 0;
  for (const m of src.matchAll(re)) {
    const at = m.index ?? 0;
    if (at > last) blocks.push({ kind: 'md', text: src.slice(last, at) });
    blocks.push({ kind: 'details', title: m[1].trim(), text: m[2] });
    last = at + m[0].length;
  }
  if (last < src.length) blocks.push({ kind: 'md', text: src.slice(last) });
  return blocks;
}

const blocks = splitBlocks(doc);

function Md({ text }: { text: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={mdComponents}>
      {text}
    </ReactMarkdown>
  );
}

export function HowItWorksPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-modal="true" aria-label="How it works">
      <div className="absolute inset-0 bg-foreground/30 backdrop-blur-sm" onClick={onClose} />
      <aside className="absolute right-0 top-0 flex h-full w-full max-w-3xl flex-col border-l bg-background shadow-2xl animate-fade-in">
        <div className="flex items-center justify-between border-b px-6 py-3">
          <span className="text-sm font-medium text-muted-foreground">How it works</span>
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close">
            <X className="h-4 w-4" />
          </Button>
        </div>
        <div className="overflow-y-auto px-6 py-6">
          <article className="space-y-4 text-sm leading-relaxed">
            {blocks.map((b, i) =>
              b.kind === 'md' ? (
                <Md key={i} text={b.text} />
              ) : (
                <details key={i} className="group rounded-lg border bg-card">
                  <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-sm font-medium hover:bg-muted/50 [&::-webkit-details-marker]:hidden">
                    <ChevronRight className="h-4 w-4 text-muted-foreground transition-transform group-open:rotate-90" />
                    {b.title}
                  </summary>
                  <div className="space-y-4 border-t px-4 py-4">
                    <Md text={b.text} />
                  </div>
                </details>
              ),
            )}
          </article>
        </div>
      </aside>
    </div>
  );
}
