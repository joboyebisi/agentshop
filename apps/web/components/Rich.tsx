import { Fragment, type ReactNode } from 'react';

/** Minimal, safe rendering of model text: paragraphs, numbered/bulleted lines and **bold**. No HTML is ever injected.
 *  Models often put an explanation line between numbered items ("1. … / detail / 2. …"); the count keeps going
 *  across those breaks instead of restarting at 1, and indented "- " lines stay with the item above them. */
function inline(s: string): ReactNode[] {
  return s.split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((part, i) =>
    part.startsWith('**') && part.endsWith('**') ? <strong key={i}>{part.slice(2, -2)}</strong> : <Fragment key={i}>{part.replace(/^#+\s*/, '')}</Fragment>);
}

export default function Rich({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: { text: string; sub: string[] }[] } | null = null;
  let next = 1;
  const flush = () => {
    if (!list) return;
    const body = list.items.map((it, i) => (
      <li key={i}>{inline(it.text)}{it.sub.length > 0 && <ul className="rich-sub">{it.sub.map((s, j) => <li key={j}>{inline(s)}</li>)}</ul>}</li>));
    blocks.push(list.ordered ? <ol key={blocks.length} start={next} className="rich-list">{body}</ol> : <ul key={blocks.length} className="rich-list">{body}</ul>);
    if (list.ordered) next += list.items.length;
    list = null;
  };
  for (const raw of text.split('\n')) {
    const line = raw.trim();
    const num = line.match(/^\d+[.)]\s+(.*)$/), bullet = line.match(/^[-*•]\s+(.*)$/);
    if (num) {
      if (!list || !list.ordered) { flush(); list = { ordered: true, items: [] }; }
      list.items.push({ text: num[1], sub: [] });
    } else if (bullet && /^\s{2,}|^\t/.test(raw) && list?.items.length) {
      list.items[list.items.length - 1].sub.push(bullet[1]);
    } else if (bullet) {
      if (!list || list.ordered) { flush(); list = { ordered: false, items: [] }; }
      list.items.push({ text: bullet[1], sub: [] });
    } else if (line) {
      flush();
      blocks.push(<p key={blocks.length}>{inline(line)}</p>);
    } else {
      flush();
    }
  }
  flush();
  return <div className="rich">{blocks}</div>;
}
