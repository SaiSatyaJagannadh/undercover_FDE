import type { JSX } from "react";

// What the Copilot writes: paragraphs, lists, small tables, headings, bold and
// code. Built as React elements, never as HTML, with claim ids linked.
const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|CLM-\d{4}(?:-E\d+)?)/;

function inline(text: string): JSX.Element[] {
  return text.split(INLINE).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4)
      return <strong key={i}>{inline(part.slice(2, -2))}</strong>;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2)
      return <code key={i}>{part.slice(1, -1)}</code>;
    if (/^CLM-\d{4}/.test(part))
      return (
        <a key={i} href={`#/claims/${part}`}>
          {part}
        </a>
      );
    return <span key={i}>{part}</span>;
  });
}

function cells(row: string): string[] {
  return row
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());
}

function table(lines: string[], key: number): JSX.Element {
  const [head, , ...body] = lines;
  return (
    <table key={key}>
      <thead>
        <tr>
          {cells(head).map((cell, i) => (
            <th key={i}>{inline(cell)}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {body.map((row, r) => (
          <tr key={r}>
            {cells(row).map((cell, i) => (
              <td key={i}>{inline(cell)}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const BULLET = /^\s*[-*]\s+/;
const NUMBER = /^\s*\d+\.\s+/;

function list(lines: string[], key: number): JSX.Element {
  const items = lines.map((line, i) => (
    <li key={i}>{inline(line.replace(BULLET, "").replace(NUMBER, ""))}</li>
  ));
  return NUMBER.test(lines[0] ?? "") ? (
    <ol key={key}>{items}</ol>
  ) : (
    <ul key={key}>{items}</ul>
  );
}

function block(lines: string[], key: number): JSX.Element {
  const first = lines[0] ?? "";
  if (first.trim().startsWith("|") && lines.length > 1)
    return table(lines, key);
  if (lines.every((line) => BULLET.test(line) || NUMBER.test(line)))
    return list(lines, key);
  if (first.startsWith("#") && lines.length === 1)
    return <h4 key={key}>{inline(first.replace(/^#+ */, ""))}</h4>;
  return (
    <p key={key}>
      {lines.map((line, i) => (
        <span key={i}>
          {i > 0 && <br />}
          {inline(line)}
        </span>
      ))}
    </p>
  );
}

/** An answer in markdown, shown formatted. */
export function Markdown({ text }: Readonly<{ text: string }>) {
  const blocks = text
    .trim()
    .split(/\n\s*\n/)
    .map((chunk) => chunk.split("\n").filter((line) => line.trim()));
  return (
    <div className="markdown">{blocks.map((lines, i) => block(lines, i))}</div>
  );
}
