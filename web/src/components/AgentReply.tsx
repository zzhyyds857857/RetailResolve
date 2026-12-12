import { Fragment } from "react";

function inline(text: string) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\[RRV2\.[A-Z0-9._]+\])/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={i}>{part.slice(1, -1)}</code>;
    if (/^\[RRV2\.[A-Z0-9._]+\]$/.test(part)) return <code className="reply-citation" key={i}>{part.slice(1, -1)}</code>;
    return <Fragment key={i}>{part}</Fragment>;
  });
}

const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());

export function AgentReply({ text }: { text: string }) {
  const lines = text.split("\n");
  const body = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.startsWith("```")) {
      const start = i;
      const code = [];
      while (++i < lines.length && !lines[i].startsWith("```")) code.push(lines[i]);
      body.push(<pre key={start}><code>{code.join("\n")}</code></pre>);
    } else if (/^([-*]|\d+\.) /.test(line)) {
      const start = i;
      const List = /^\d/.test(line) ? "ol" : "ul";
      const pattern = List === "ol" ? /^\d+\. / : /^[-*] /;
      while (i + 1 < lines.length && pattern.test(lines[i+1])) i++;
      body.push(<List key={start}>{lines.slice(start, i+1).map((item,j)=><li key={j}>{inline(item.replace(pattern, ""))}</li>)}</List>);
    } else if (line.startsWith("> ")) {
      body.push(<blockquote key={i}>{inline(line.slice(2))}</blockquote>);
    } else if (line.trim().startsWith("|") && /^\s*\|[ :|-]+\|\s*$/.test(lines[i + 1] ?? "")) {
      const start = i;
      const headings = cells(line);
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].trim().startsWith("|")) rows.push(cells(lines[i++]));
      i--;
      body.push(<div className="reply-table" key={start}><table><thead><tr>
        {headings.map((cell, j) => <th key={j} scope="col">{inline(cell)}</th>)}
      </tr></thead><tbody>{rows.map((row, j) => <tr key={j}>
        {row.map((cell, k) => <td key={k}>{inline(cell)}</td>)}
      </tr>)}</tbody></table></div>);
    } else {
      body.push(<div key={i}>{line ? inline(line.replace(/^#{1,4} /, "")) : <br />}</div>);
    }
  }
  return <div className="agent-reply">{body}</div>;
}
