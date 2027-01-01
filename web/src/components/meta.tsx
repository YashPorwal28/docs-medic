"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { get } from "@/lib/api";
import type { Meta } from "@/lib/types";

const MetaContext = createContext<Meta | null>(null);

export const useMeta = () => useContext(MetaContext);

export function MetaProvider({ children }: { children: React.ReactNode }) {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [unknown, setUnknown] = useState(false);
  useEffect(() => {
    let retry: ReturnType<typeof setTimeout>;
    const load = () =>
      get<Meta>("meta").then(
        (next) => {
          setMeta(next);
          setUnknown(false);
        },
        () => {
          setUnknown(true);
          retry = setTimeout(load, 5000);
        },
      );
    void load();
    return () => clearTimeout(retry);
  }, []);
  return (
    <MetaContext value={meta}>
      {(unknown || meta?.provider === "scripted") && (
        <p className="border-b border-ink bg-sunken px-4 py-1.5 text-sm font-semibold sm:px-8">
          {unknown
            ? "Provider unknown: the server did not say whether its diagnoses are model output or canned"
            : "Scripted demo provider: diagnoses and fixes on this server are canned, not model output"}
        </p>
      )}
      {children}
    </MetaContext>
  );
}
