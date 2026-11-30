export function quoteIntoDraft(draft: string, text: string) {
  const excerpt = text.trim();
  if (!excerpt) return draft;
  const quoted = excerpt.split(/\r\n|\r|\n/).map(line => "> " + line).join("\n");
  return (draft ? draft + (draft.endsWith("\n") ? "" : "\n") : "") + quoted + "\n";
}

export function messageParagraphs(text: string) {
  const paragraphs: { quote: boolean; lines: string[] }[] = [];
  for (const line of text.split(/\r\n|\r|\n/)) {
    const quote = /^>(?:[ \t]|$)/.test(line);
    const content = quote ? line.replace(/^>[ \t]?/, "") : line;
    const last = paragraphs.at(-1);
    if (last && last.quote === quote) last.lines.push(content);
    else paragraphs.push({ quote, lines: [content] });
  }
  return paragraphs;
}
