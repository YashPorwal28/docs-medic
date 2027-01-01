import { STATUS_LABEL } from "@/lib/format";
import { clean, inlineCode } from "@/lib/text";
import type { RunStatus } from "@/lib/types";

const TONE: Partial<Record<RunStatus, string>> = {
  failed: "text-alarm",
  diagnosed: "text-alarm",
  healthy: "text-verified",
  approved: "text-verified",
  awaiting_approval: "text-verified",
};

export function Status({ status }: { status: RunStatus }) {
  return <span className={`font-semibold ${TONE[status] ?? ""}`}>{STATUS_LABEL[status]}</span>;
}

export function Section({
  id,
  title,
  note,
  children,
}: {
  id?: string;
  title: string;
  note?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section id={id} className="scroll-mt-4 border-t border-ink pt-3">
      <div className="mb-4 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="text-lg font-bold">{title}</h2>
        {note && <p className="text-sm text-muted">{note}</p>}
      </div>
      {children}
    </section>
  );
}

export function Problem({ children }: { children: React.ReactNode }) {
  return (
    <p role="alert" className="border-l-4 border-alarm py-1 pl-3 text-sm">
      {children}
    </p>
  );
}

/** Server messages quote commands in backticks. */
export function Quoted({ text }: { text: string }) {
  return inlineCode(clean(text)).map((part, index) =>
    index % 2 ? (
      <code key={index} className="bg-sunken px-1 font-mono text-[0.8125rem]">
        {part}
      </code>
    ) : (
      part
    ),
  );
}
