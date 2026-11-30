import { useEffect, useState } from "react";
import { api } from "../lib/api";
type Metrics = {
  answers: number;
  latencySamples: number;
  p50Ms: number | null;
  p95Ms: number | null;
  cacheHitRate: number | null;
  tiers: Record<string, number>;
  usageToday: Record<string, { calls: number; prompt_tokens: number; completion_tokens: number }>;
};
function latency(ms: number | null) {
  if (ms === null) return "Not measured";
  if (ms < 1) return "<1 ms";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;
}
export default function OperationsPanel() {
  const [data, setData] = useState<Metrics | null>(null),
    [error, setError] = useState("");
  useEffect(() => {
    api
      .get<Metrics>("/product/operations")
      .then(setData)
      .catch((e) => setError(String(e)));
  }, []);
  return (
    <section>
      <h2>Answer telemetry · last 30 days</h2>
      {error && <p role="alert">{error}</p>}
      {data ? (
        <>
          <p>
            {data.answers} traced answers · {data.latencySamples} latency
            measurements. Covers routes that emit answer traces.
          </p>
          <div className="product-metrics">
            <article>
              <strong>Median response time</strong>
              <p>
                {latency(data.p50Ms)}
              </p>
            </article>
            <article>
              <strong>95th percentile</strong>
              <p>
                {latency(data.p95Ms)}
              </p>
            </article>
            <article>
              <strong>Cache hit rate</strong>
              <p>
                {data.cacheHitRate === null
                  ? "Not measured"
                  : `${(data.cacheHitRate * 100).toFixed(1)}%`}
              </p>
            </article>
          </div>
          <p>
            {Object.entries(data.tiers)
              .map(([t, n]) => `Tier ${t}: ${n} answers`)
              .join(" · ")}
          </p>
          <h3>Recorded model usage today</h3>
          {Object.keys(data.usageToday).length ? <ul>{Object.entries(data.usageToday).map(([tier, usage]) =>
            <li key={tier}>{tier === "tier1" ? "Tier 1" : "Tier 2"} · {usage.calls} calls · {usage.prompt_tokens + usage.completion_tokens} tokens</li>
          )}</ul> : <p>No token usage recorded today.</p>}
          <p>
            Response latency is separate from the human time-to-insight
            experiment.
          </p>
        </>
      ) : (
        <p>Loading telemetry…</p>
      )}
    </section>
  );
}
