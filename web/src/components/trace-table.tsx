import { duration, usd } from "@/lib/format";
import { clean } from "@/lib/text";
import type { NodeTrace } from "@/lib/types";
import { Section } from "./ui";

/** Consecutive runs of one node (one per step while executing) are shown as a single row. */
function grouped(trace: NodeTrace[]) {
  const groups: (NodeTrace & { times: number })[] = [];
  for (const entry of trace) {
    const last = groups.at(-1);
    if (last?.node === entry.node) {
      last.times += 1;
      last.duration_ms += entry.duration_ms;
      last.calls = [...last.calls, ...entry.calls];
      if (entry.status === "error") last.status = "error";
    } else {
      groups.push({ ...entry, times: 1 });
    }
  }
  return groups;
}

export function TraceTable({ trace, scripted }: { trace: NodeTrace[]; scripted: boolean }) {
  if (trace.length === 0) return null;
  return (
    <Section
      title="Trace"
      note={scripted ? "Scripted demo provider: no model was called, so tokens and cost are zero" : undefined}
    >
      <div className="overflow-x-auto" tabIndex={0}>
        <table className="w-full min-w-[44rem] border-collapse text-sm">
          <thead>
            <tr className="border-b border-ink text-left">
              {["Node", "Model", "Tier"].map((h) => (
                <th key={h} className="py-1 pr-4">
                  {h}
                </th>
              ))}
              {["Tokens in", "Tokens out", "Cost", "Time"].map((h) => (
                <th key={h} className="py-1 pr-4 text-right">
                  {h}
                </th>
              ))}
              <th className="py-1">Status</th>
            </tr>
          </thead>
          <tbody>
            {grouped(trace).flatMap((node, index) => {
              const name = `${node.node.replaceAll("_", " ")}${node.times > 1 ? ` (${node.times}×)` : ""}`;
              const status = (value: string) => (
                <td className={`py-1 ${value === "ok" ? "" : "text-alarm"}`}>{value}</td>
              );
              const calls = node.calls.map((call, n) => (
                <tr key={`${index}-${n}`} className="border-b border-rule">
                  <td className="py-1 pr-4">{n === 0 ? name : ""}</td>
                  <td className="py-1 pr-4 font-mono text-xs">{clean(call.model)}</td>
                  <td className="py-1 pr-4">{call.tier}</td>
                  <td className="py-1 pr-4 text-right">
                    {call.input_tokens}
                    {call.cached_tokens > 0 && ` (${call.cached_tokens} cached)`}
                  </td>
                  <td className="py-1 pr-4 text-right">{call.output_tokens}</td>
                  <td className="py-1 pr-4 text-right">
                    {usd(call.cost_usd)}
                    {call.cache_hit && " (cache)"}
                  </td>
                  <td className="py-1 pr-4 text-right">{duration(call.latency_ms)}</td>
                  {status(call.status)}
                </tr>
              ));
              // A node can fail after its model calls succeeded, so its own status needs a row.
              if (calls.length > 0 && node.status === "ok") return calls;
              return [
                ...calls,
                <tr key={index} className="border-b border-rule">
                  <td className="py-1 pr-4">{name}</td>
                  <td colSpan={5} />
                  <td className="py-1 pr-4 text-right">{duration(node.duration_ms)}</td>
                  {status(node.status)}
                </tr>,
              ];
            })}
          </tbody>
        </table>
      </div>
    </Section>
  );
}
