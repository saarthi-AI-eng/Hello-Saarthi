import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAuthStore } from "../stores/auth.store";

import FeedbackSummary from "../components/FeedbackSummary";
import OperationsPanel from "../components/OperationsPanel";
import "./Product.css";
type Metric = { status: string; value: number | null; target: number };
type Case = {
  id: string;
  question: string;
  answer: string;
  reference: string;
  reviews?: Record<string, string>;
  adjudication?: { verdict: string; rationale: string };
};
type Run = {
  id: number;
  created: string;
  data: {
    title: string;
    commit: string;
    dataset: string;
    model: string;
    protocol?: string;
    cases: Case[];
    regression?: Record<string, unknown>;
  };
  metrics: Record<string, Metric>;
};
const sections = [{id:"activity", label:"Platform activity"}, {id:"quality", label:"Answer quality"}, {id:"evaluation", label:"Evaluation"}] as const;
const labels: Record<string, string> = {
  accuracy: "Domain accuracy",
  speed: "Time-to-insight gain",
  code: "Coding success",
};
const display = (name: string, value: number | null) =>
  value === null
    ? "Not verified"
    : name === "speed"
      ? `${value.toFixed(2)}×`
      : `${(value * 100).toFixed(1)}%`;
function saveFile(name: string, data: unknown) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export default function ProductPage() {
  const user = useAuthStore((s) => s.user),
    role = user?.role;
  const [params, setParams] = useSearchParams();
  const view = sections.find(section => section.id === params.get("view"))?.id || "activity";
  const [runs, setRuns] = useState<Run[]>([]);
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [payload, setPayload] = useState(""),
    [baseline, setBaseline] = useState("");
  const [runSearch, setRunSearch] = useState("");
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [sources, setSources] = useState<Record<string, string>>({});
  const allowed = role === "admin";
  const loadRuns = useCallback(async () => {
    setLoadingRuns(true);
    try {
      setRuns(await api.get<Run[]>("/product/evaluations"));
    } finally {
      setLoadingRuns(false);
    }
  }, []);

  useEffect(() => {
    if (allowed && view === "evaluation") void loadRuns().catch(error => setError(String(error)));
  }, [allowed, loadRuns, view]);

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await fn();
      await loadRuns();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const base = runs.find((r) => String(r.id) === baseline);
  const visibleRuns = runs.filter(run => [run.data.title, run.data.model, run.data.dataset]
    .some(value => value.toLowerCase().includes(runSearch.trim().toLowerCase())));
  if (!allowed) return <main className="product-page"><h1>Admin access required</h1><p>Platform analytics is available to administrators.</p><Link className="btn btn-secondary" to="/courses">Go to My Courses</Link></main>;
  return (
    <main className="product-page platform-analytics">
      <header>
        <p className="eyebrow">Admin workspace</p>
        <h1>Platform analytics</h1>
        <p>Monitor platform activity, understand student feedback, and assess progress against evaluation targets.</p>
      </header>
      <nav className="analytics-nav" aria-label="Analytics sections">
        {sections.map(section => <button key={section.id} type="button" aria-pressed={view === section.id}
          onClick={() => {
            const next = new URLSearchParams(params);
            if (section.id === "activity") next.delete("view");
            else next.set("view", section.id);
            setParams(next);
          }}>{section.label}</button>)}
      </nav>
      {view === "activity" && <>
        <p className="analytics-intro">Check the token usage and answer traces recorded by the platform. Billing totals require provider cost data.</p>
        <OperationsPanel />
      </>}
      {view === "quality" && <>
        <p className="analytics-intro">Filter anonymous student feedback and correction activity by date to spot patterns worth investigating. A helpful rating reflects the student’s experience. Accuracy is measured in Evaluation.</p>
        <FeedbackSummary />
      </>}
      {view === "evaluation" && <>
        <p className="analytics-intro">Compare measured runs with a baseline or import a new benchmark. Case reviews here score benchmark evidence. Teachers handle individual student requests in their teaching workspace.</p>
        {error && <p role="alert">{error}</p>}
        <div className="review-actions">
          <button type="button" disabled={busy || loadingRuns} onClick={() => void act(async () => {})}>Refresh runs</button>
          <button type="button" disabled={!visibleRuns.length || loadingRuns} onClick={() => saveFile("saarthi-evaluations.json", visibleRuns)}>Export displayed runs</button>
        </div>
      {role === "admin" && (
        <details className="analytics-import">
          <summary>Import an evaluation run</summary>
          <section>
          <p>
            Upload measured evidence prepared with the evaluation workbook.
            Human reviews are recorded here after import.
          </p>
          <input
            type="file"
            accept=".json,application/json"
            aria-label="Evaluation file"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f)
                f.text()
                  .then(setPayload)
                  .catch((e) => setError(String(e)));
            }}
          />
          <details>
            <summary>Inspect imported data</summary>
            <textarea
              aria-label="Evaluation JSON"
              rows={8}
              value={payload}
              onChange={(e) => setPayload(e.target.value)}
            />
          </details>
          <button
            disabled={busy || !payload}
            onClick={() =>
              act(async () => {
                await api.post("/product/evaluations", JSON.parse(payload));
                setPayload("");
              })
            }
          >
            Save run
          </button>
          <button
            onClick={() =>
              saveFile("evaluation-template.json", {
                title: "Baseline",
                commit: "REPLACE_WITH_COMMIT",
                dataset: "domain-v1",
                model: "configured-model",
                protocol:
                  "Describe held-out sources, task order and test environment.",
                cases: [],
                timings: [],
                codeCases: [],
                regression: {},
              })
            }
          >
            Download empty template
          </button>
          </section>
        </details>
      )}
      <section>
        <h2>Evaluation results</h2>
        <p>
          Targets: 45/50 correct answers, median 10× gain over 20 tasks with
          five participants each, and 27/30 coding exercises passing all tests.
        </p>
        <label>Filter runs<input value={runSearch} onChange={event => setRunSearch(event.target.value)} placeholder="Run title, model, or dataset" /></label>
        <label>
          Compare with baseline
          <select
            value={baseline}
            onChange={(e) => setBaseline(e.target.value)}
          >
            <option value="">No comparison</option>
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.data.title}
              </option>
            ))}
          </select>
        </label>
        {loadingRuns ? <p role="status">Loading evaluation runs…</p> : !visibleRuns.length && (
          <p>{runs.length ? "No runs match this filter." : "No measured runs yet. Missing evidence stays pending."}</p>
        )}
        {!loadingRuns && visibleRuns.map((run) => (
          <article key={run.id}>
            <h3>{run.data.title}</h3>
            <p>
              {run.data.commit} · {run.data.dataset} · {run.data.model} ·{" "}
              {new Date(run.created).toLocaleString()}
            </p>
            <div className="product-metrics">
              {Object.entries(run.metrics).map(([name, m]) => (
                <article key={name}>
                  <strong>{labels[name] || name}</strong>
                  <p>{display(name, m.value)}</p>
                  <span className={`metric-status ${m.status}`}>
                    {m.status.replaceAll("_", " ")}
                  </span>
                  <p>Target: {display(name, m.target)}</p>
                  {base && base.id !== run.id && (
                    <small>
                      Baseline:{" "}
                      {display(name, base.metrics[name]?.value ?? null)}
                    </small>
                  )}
                </article>
              ))}
            </div>
            {run.data.protocol && <p>Protocol: {run.data.protocol}</p>}
            {!!Object.keys(run.data.regression || {}).length && (
              <details>
                <summary>Supporting AI regression evidence</summary>
                <pre>{JSON.stringify(run.data.regression, null, 2)}</pre>
              </details>
            )}
            <details>
              <summary>Review benchmark cases ({run.data.cases.length})</summary>
              {run.data.cases.map((c) => {
                const key = `${run.id}-${c.id}`;
                const disputed =
                  Object.keys(c.reviews || {}).length >= 2 &&
                  new Set(Object.values(c.reviews || {})).size > 1;
                return (
                  <article key={c.id}>
                    <h4>{c.question}</h4>
                    <p>{c.answer}</p>
                    <blockquote>{c.reference}</blockquote>
                    <p>
                      {Object.keys(c.reviews || {}).length} reviewer(s) · Your
                      rating: {c.reviews?.[String(user?.id)] || "Not reviewed"}
                    </p>
                    {c.adjudication ? (
                      <p>
                        Adjudicated: {c.adjudication.verdict} —{" "}
                        {c.adjudication.rationale}
                      </p>
                    ) : (
                      ["correct", "partial", "incorrect"].map((v) => (
                        <button
                          key={v}
                          disabled={busy}
                          onClick={() =>
                            act(() =>
                              api.post(
                                `/product/evaluations/${run.id}/cases/${encodeURIComponent(c.id)}/review`,
                                { verdict: v },
                              ),
                            )
                          }
                        >
                          {v}
                        </button>
                      ))
                    )}
                    {disputed && !c.adjudication && (
                      <p role="status">
                        Disagreement: independent admin adjudication required.
                      </p>
                    )}
                    {role === "admin" &&
                      disputed &&
                      !c.adjudication &&
                      !c.reviews?.[String(user?.id)] && (
                        <div>
                          <label>
                            Adjudication rationale
                            <input
                              value={sources[key] || ""}
                              onChange={(e) =>
                                setSources({
                                  ...sources,
                                  [key]: e.target.value,
                                })
                              }
                            />
                          </label>
                          {["correct", "partial", "incorrect"].map((v) => (
                            <button
                              key={v}
                              disabled={busy || !sources[key]?.trim()}
                              onClick={() =>
                                act(() =>
                                  api.post(
                                    `/product/evaluations/${run.id}/cases/${encodeURIComponent(c.id)}/adjudicate`,
                                    { verdict: v, rationale: sources[key] },
                                  ),
                                )
                              }
                            >
                              Resolve as {v}
                            </button>
                          ))}
                        </div>
                      )}
                  </article>
                );
              })}
            </details>
          </article>
        ))}
      </section>
      </>}
    </main>
  );
}
