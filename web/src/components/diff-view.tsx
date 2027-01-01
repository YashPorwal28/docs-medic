import { parseDiff, type DiffLine } from "@/lib/diff";
import { clean } from "@/lib/text";

export function DiffView({ diff }: { diff: string }) {
  return (
    <div className="space-y-4">
      {parseDiff(diff).map((file) => (
        <div key={file.path} className="border border-rule">
          <p className="border-b border-rule px-3 py-1.5 font-mono text-sm font-semibold">
            {clean(file.path)}
          </p>
          <div className="overflow-x-auto" tabIndex={0}>
            <table className="w-full border-collapse font-mono text-[0.8125rem]">
              <thead className="sr-only">
                <tr>
                  <th>Old line</th>
                  <th>New line</th>
                  <th>Change</th>
                  <th>Text</th>
                </tr>
              </thead>
              <tbody>
                {file.lines.map((line, index) => (
                  <Row key={index} line={line} />
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
}

function Row({ line }: { line: DiffLine }) {
  if (line.kind === "hunk" || line.kind === "note") {
    return (
      <tr className="text-muted">
        <td colSpan={4} className="border-y border-rule px-3 py-0.5 text-xs">
          {clean(line.text)}
        </td>
      </tr>
    );
  }
  const tone =
    line.kind === "added" ? "bg-added" : line.kind === "removed" ? "bg-removed text-muted" : "";
  const number = "w-10 px-1.5 text-right align-top whitespace-nowrap text-muted select-none";
  return (
    <tr className={tone}>
      <td className={number}>{line.kind === "added" ? "" : line.before}</td>
      <td className={number}>{line.kind === "removed" ? "" : line.after}</td>
      <td className="w-5 text-center align-top font-bold select-none">
        {line.kind === "added" ? "+" : line.kind === "removed" ? "−" : ""}
      </td>
      <td className="pr-3 whitespace-pre">{clean(line.text)}</td>
    </tr>
  );
}
