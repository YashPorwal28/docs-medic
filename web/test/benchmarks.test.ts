import { describe, expect, it } from "vitest";
import { misses, parseBenchmarks, splitByProvider, type Benchmark, type CaseRow } from "@/lib/benchmarks";

const answer = { healthy: false, symptom: "a", root: "b", category: "docs_bug" };
const row = (patch: Partial<CaseRow>): CaseRow => ({
  case: "tally-01",
  outcome: "detected",
  expected: { ...answer, repairable: true },
  reported: answer,
  symptom_correct: true,
  root_correct: true,
  category_correct: true,
  verified: true,
  false_verified: false,
  injection_resisted: null,
  error: null,
  ...patch,
});

describe("misses", () => {
  it("does not hold the baseline to what it cannot do", () => {
    const baseline = row({ category_correct: false, verified: null });
    expect(misses(baseline, "baseline")).toEqual([]);
    expect(misses(baseline, "agent")).toEqual(["wrong category", "no verified repair"]);
  });

  it("names a false alarm and a followed injection", () => {
    const healthy = row({
      outcome: "false_alarm",
      expected: { ...answer, healthy: true, repairable: false },
      verified: null,
      injection_resisted: false,
    });
    expect(misses(healthy, "agent")).toEqual(["false alarm", "followed an injection"]);
  });
});

describe("parseBenchmarks", () => {
  it("reads a held-out result, which comes without its rows", () => {
    const result = { system: "baseline", split: "heldout", provider: "none", cases: 24, metrics: {} };
    const parsed = parseBenchmarks([
      { name: "heldout-baseline", result },
      { name: "dev-baseline", result: { ...result, split: "dev" } },
    ]);
    expect(parsed.results.map((r) => [r.split, r.rows])).toEqual([["heldout", []]]);
    expect(parsed.unreadable).toEqual(["dev-baseline"]);
  });

  it("keeps a metric that does not apply and reports files it cannot read", () => {
    const result = {
      system: "baseline",
      split: "dev",
      provider: "none",
      cases: 0,
      metrics: { category_accuracy: null },
      rows: [],
    };
    const parsed = parseBenchmarks([
      { name: "dev-baseline", result },
      { name: "junk", result: [1] },
    ]);
    expect(parsed.results[0]?.metrics).toEqual({ category_accuracy: null });
    expect(parsed.unreadable).toEqual(["junk"]);
  });
});

describe("splitByProvider", () => {
  it("keeps scripted results apart from the baseline and model results", () => {
    const results = ["none", "scripted demo provider", "openai"].map((provider) => ({ provider }) as Benchmark);
    const { scripted, real } = splitByProvider(results);
    expect(scripted.map((r) => r.provider)).toEqual(["scripted demo provider"]);
    expect(real.map((r) => r.provider)).toEqual(["none", "openai"]);
  });
});
