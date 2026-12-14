import { useState, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  Plus,
  ShieldCheck,
  Server,
  Search,
  ChevronRight,
  CheckCircle2,
  Clock3,
  Database,
  Download,
  BookOpen,
} from "lucide-react";
import {
  AreaChart,
  Area,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ReactFlow, Background } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Button } from "./components/ui/button";
import "./style.css";
import { Operations, Diagram } from "./Operations";
type Data = Record<string, any>;
let token = "";
async function api(path: string, data?: Data) {
  const res = await fetch("/api/" + path, {
    method: data ? "POST" : "GET",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: "Bearer " + token } : {}),
    },
    body: data ? JSON.stringify(data) : undefined,
  });
  const json = await res.json();
  if (!res.ok)
    throw Error(
      typeof json.detail === "string"
        ? json.detail
        : "Request failed " + res.status,
    );
  return json;
}
const time = (t: string) => new Date(t).toISOString().slice(11, 19);
const pretty = (x: any) => JSON.stringify(x, null, 2);
function Trail({ steps }: { steps: Data[] }) {
  const nodes = steps.map((x, i) => ({
    id: String(i),
    position: { x: (i % 4) * 185, y: Math.floor(i / 4) * 90 },
    data: { label: x.stage.replaceAll("_", " ") },
    style: { color: "#10685f", border: "1px solid #9dd5c8", borderRadius: 10 },
  }));
  return (
    <div style={{ height: 350 }}>
      <ReactFlow
        key={steps.length}
        fitView
        nodes={nodes}
        edges={nodes.slice(1).map((_, i) => ({
          id: "e" + i,
          source: String(i),
          target: String(i + 1),
        }))}
      >
        <Background />
      </ReactFlow>
    </div>
  );
}
function App() {
  const [severity, setSeverity] = useState(""),
    [status, setStatus] = useState(""),
    [date, setDate] = useState("");
  const [items, list] = useState<Data[]>([]),
    [id, select] = useState(""),
    [s, set] = useState<Data>({}),
    [tab, open] = useState("Overview"),
    [health, mode] = useState<Data>({}),
    [err, error] = useState(""),
    [busy, wait] = useState(false),
    [filter, search] = useState(""),
    [scenario, choose] = useState("storage"),
    [pages, edit] = useState(96),
    [comment, note] = useState(""),
    [auth, login] = useState(0),
    [docs, found] = useState<Data[]>([]);
  const path = "incidents/" + id;
  useEffect(() => {
    if (!id || !["queued", "running"].includes(s.status)) return;
    const abort = new AbortController();
    async function follow() {
      const response = await fetch("/api/" + path + "/events", {
        headers: token ? { Authorization: "Bearer " + token } : {},
        signal: abort.signal,
      });
      if (!response.ok || !response.body) return;
      const stream = response.body
        .pipeThrough(new TextDecoderStream())
        .getReader();
      let buffer = "";
      while (!abort.signal.aborted) {
        const chunk = await stream.read();
        if (chunk.done) break;
        buffer += chunk.value;
        const events = buffer.split("\n\n");
        buffer = events.pop() || "";
        for (const event of events)
          if (event.startsWith("data: ") && !abort.signal.aborted)
            set(JSON.parse(event.slice(6)));
      }
    }
    follow().catch(() => {
      /* The existing polling interval handles reconnects. */
    });
    return () => abort.abort();
  }, [path, s.status, auth]);
  useEffect(() => {
    let valid = true;
    async function load() {
      try {
        const h = await api("health");
        if (valid) mode(h);
        if (h.mode === "enterprise" && !token) return;
        const all = await api("incidents");
        if (!valid) return;
        list(all);
        if (!id && all.length) select(all[0].id);
        if (id) {
          const current = await api(path);
          if (valid) set(current);
        }
      } catch (e) {
        if (valid) error(String(e));
      }
    }
    load();
    const interval = setInterval(load, 2200);
    return () => {
      valid = false;
      clearInterval(interval);
    };
  }, [id, auth]);
  function pick(x: string) {
    set({});
    select(x);
    open("Overview");
    note("");
    error("");
  }
  async function act(fn: () => Promise<void>) {
    wait(true);
    error("");
    try {
      await fn();
      login((x) => x + 1);
    } catch (e) {
      error(String(e));
    } finally {
      wait(false);
    }
  }
  function simulate() {
    act(async () => {
      const r = await api("incidents", {
        event_id: crypto.randomUUID(),
        service: "ledger",
        host: "db-01",
        severity: "critical",
        timestamp: new Date().toISOString(),
        summary: ["storage", "conflict", "missing"].includes(scenario)
          ? "Database write failure"
          : "Service response delayed",
        fixture: scenario,
      });
      pick(r.id);
    });
  }
  const a = s.alert_details,
    r = s.rca_report,
    v = s.validation_results,
    p = s.remediation_plan;
  function review(action: string) {
    act(async () => {
      await api(path + "/review", {
        action,
        comment,
        version: p.version,
        hash: s.remediation_hash,
        ...(action === "edit" ? { pages } : {}),
      });
      set({ ...s, status: "queued" });
      note("");
    });
  }
  const evidence: Data[] = [...(s.evidence || [])].sort((a, b) =>
    a.timestamp.localeCompare(b.timestamp),
  );
  const chart = evidence
    .filter((x) => x.source === "zabbix")
    .map((x) => ({ time: time(x.timestamp), utilization: x.value }));
  return (
    <>
      <header>
        <Activity size={28} />
        <b>Tracewell</b>
        <span>Incident investigations</span>
        {(health.mode === "demo" || token) && (
          <Button
            onClick={() =>
              open(tab === "Operations" ? "Overview" : "Operations")
            }
          >
            {tab === "Operations" ? "Workbench" : "Operations"}
          </Button>
        )}
        <small>
          {health.mode} · {health.sandbox}
        </small>
      </header>
      <div className="shell">
        <aside>
          <div className="row">
            <h3>Incidents</h3>
            <span>{items.length}</span>
          </div>
          {health.mode === "enterprise" ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                token = String(new FormData(e.currentTarget).get("token"));
                pick("");
                list([]);
                found([]);
                login(auth + 1);
                error("");
                e.currentTarget.reset();
              }}
            >
              <input
                type="password"
                name="token"
                placeholder="OIDC access token"
              />
              <Button>Connect</Button>
              {token && (
                <Button
                  type="button"
                  onClick={() => {
                    token = "";
                    pick("");
                    list([]);
                    found([]);
                    login(auth + 1);
                  }}
                >
                  Sign out
                </Button>
              )}
            </form>
          ) : (
            <>
              <select
                aria-label="Scenario"
                value={scenario}
                onChange={(e) => choose(e.target.value)}
              >
                <option value="storage">Storage exhaustion</option>
                <option value="conflict">Conflicting metrics</option>
                <option value="missing">Missing telemetry</option>
                <option value="cpu">CPU saturation</option>
                {[
                  "memory",
                  "pool",
                  "application",
                  "slow",
                  "network",
                  "dependency",
                  "injection",
                  "outage",
                ].map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
              <Button onClick={simulate} disabled={busy}>
                <Plus size={16} />
                Simulate incident
              </Button>
            </>
          )}
          <label className="search">
            <Search size={16} />
            <input
              placeholder="Filter incidents"
              onChange={(e) => search(e.target.value)}
            />
          </label>
          <details>
            <summary>Filters</summary>
            <select
              aria-label="Filter severity"
              value={severity}
              onChange={(e) => setSeverity(e.target.value)}
            >
              <option value="">All severities</option>
              {["critical", "high", "medium", "low"].map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
            <select
              aria-label="Filter status"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">All statuses</option>
              {Array.from(new Set(items.map((x) => x.status))).map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
            <input
              aria-label="Filter UTC date"
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
          </details>
          {items
            .filter(
              (x) =>
                (!severity || x.severity === severity) &&
                (!status || status === x.status) &&
                (!date || new Date(x.timestamp).toISOString().startsWith(date)),
            )
            .filter((x) =>
              (x.summary + x.host + x.service + x.status + x.id)
                .toLowerCase()
                .includes(filter.toLowerCase()),
            )
            .map((x) => (
              <button
                className={"item " + (x.id === id ? "selected" : "")}
                key={x.id}
                onClick={() => pick(x.id)}
              >
                <div className="row">
                  <small>{x.id.slice(0, 8)}</small>
                  <small>{time(x.timestamp)} UTC</small>
                </div>
                <strong>{x.summary}</strong>
                <div className="row">
                  <small>{x.host}</small>
                  <em>{x.status}</em>
                </div>
              </button>
            ))}
        </aside>
        <main>
          {err && <p role="alert">{err}</p>}
          {tab === "Operations" ? (
            <Operations api={api} pick={pick} />
          ) : !a ? (
            <section className="empty">
              <Database size={40} />
              <h1>{id ? "Loading investigation" : "Start an investigation"}</h1>
              <p>
                {health.mode === "demo"
                  ? "Choose a synthetic alert in the incident panel to trace evidence through review."
                  : "Connect to view your incident queue."}
              </p>
            </section>
          ) : (
            <>
              <div className="row">
                <small>
                  {a.fixture ? "SYNTHETIC" : "MONITORING"} /{" "}
                  {id.slice(0, 8).toUpperCase()}
                </small>
                <em>{s.status}</em>
              </div>
              <h1>{a.summary}</h1>
              <div className="flex flex-wrap gap-4 items-center text-slate-500">
                <strong className="text-rose-700">{a.severity}</strong>
                <Server size={16} />
                {a.host} · {a.service}
                <Clock3 size={16} />
                {a.timestamp.slice(0, 10)} {time(a.timestamp)} UTC
              </div>
              <nav>
                {[
                  "Overview",
                  "Evidence",
                  "Analysis",
                  "Remediation",
                  "Activity",
                  "Knowledge",
                ].map((t) => (
                  <button
                    className={tab === t ? "on" : ""}
                    key={t}
                    onClick={() => open(t)}
                  >
                    {t}
                  </button>
                ))}
              </nav>
              {s.error && <p role="alert">Investigation stopped · {s.error}</p>}
              {["running", "queued", "failed", "review"].includes(s.status) && (
                <div className="flex gap-2 justify-end mb-3">
                  {s.status === "failed" && (
                    <Button
                      onClick={() =>
                        act(async () => {
                          await api(path + "/recover", {});
                        })
                      }
                    >
                      Recover
                    </Button>
                  )}
                  <Button
                    variant="outline"
                    onClick={() =>
                      act(async () => {
                        await api(path + "/cancel", {});
                      })
                    }
                  >
                    Cancel investigation
                  </Button>
                </div>
              )}
              {tab === "Overview" && (
                <>
                  <div className="summary">
                    <ShieldCheck />
                    <div>
                      <small>ROOT CAUSE ASSESSMENT</small>
                      <h2>
                        {r?.assessment ||
                          s.current_stage ||
                          "Collecting evidence"}
                      </h2>
                      <p>{r?.limitations}</p>
                    </div>
                    {p && (
                      <Button onClick={() => open("Remediation")}>
                        View plan
                        <ChevronRight size={15} />
                      </Button>
                    )}
                  </div>
                  <div className="grid lg:grid-cols-[1.6fr_1fr] gap-4">
                    <section>
                      <div className="row">
                        <h3>Disk utilization</h3>
                        <small>Zabbix · %</small>
                      </div>
                      {chart.length ? (
                        <ResponsiveContainer width="100%" height={235}>
                          <AreaChart
                            data={chart}
                            margin={{ top: 18, right: 20 }}
                          >
                            <CartesianGrid vertical={false} stroke="#edf1f6" />
                            <XAxis
                              dataKey="time"
                              tick={{ fontSize: 11 }}
                              axisLine={false}
                              tickLine={false}
                            />
                            <YAxis
                              domain={[0, 100]}
                              width={34}
                              tick={{ fontSize: 11 }}
                              axisLine={false}
                              tickLine={false}
                            />
                            <Tooltip />
                            <Area
                              type="monotone"
                              dataKey="utilization"
                              strokeWidth={3}
                              stroke="#0e8877"
                              fill="#dcf5ed"
                              dot
                            />
                          </AreaChart>
                        </ResponsiveContainer>
                      ) : (
                        <p>No disk observations</p>
                      )}
                    </section>
                    <section>
                      <h3>Investigation details</h3>
                      {Object.entries({
                        "Evidence records": evidence.length,
                        Anomalies: s.anomalies?.length,
                        "Collection rounds": s.investigation_attempts,
                        Validation: v?.status,
                        "Latest run": s.execution_metrics?.seconds + " s",
                      }).map(([k, x]) => (
                        <div key={k} className="line row">
                          {k}
                          <b>{x ?? "Pending"}</b>
                        </div>
                      ))}
                    </section>
                  </div>
                  <section>
                    <h3>Key events</h3>
                    {evidence
                      .filter((e) => s.anomalies?.includes(e.evidence_id))
                      .map((x) => (
                        <div className="line" key={x.evidence_id}>
                          {time(x.timestamp)} UTC · {x.source} ·{" "}
                          <b>{x.finding}</b>
                        </div>
                      ))}
                    <p>{r?.diagnostic}</p>
                  </section>
                </>
              )}
              {tab === "Evidence" && (
                <section>
                  <h3>Timeline · UTC</h3>
                  {s.evidence_errors?.map((e: string) => (
                    <p key={e}>{e}</p>
                  ))}
                  {evidence.map((x) => (
                    <details key={x.evidence_id}>
                      <summary>
                        {time(x.timestamp)} · {x.source} · {x.finding} ·{" "}
                        {x.evidence_id}
                      </summary>
                      <pre>{pretty(x)}</pre>
                    </details>
                  ))}
                </section>
              )}
              {tab === "Analysis" && r && <Diagram state={s} />}
              {tab === "Analysis" && (
                <>
                  <section>
                    <h3>Causal chain</h3>
                    {r?.whys.map((w: Data, i: number) => (
                      <p key={i}>
                        {i + 1}. {w.finding} · {w.evidence.join(", ")}
                      </p>
                    ))}
                    <p>{r?.limitations}</p>
                  </section>
                  <section>
                    <h3>Fishbone analysis</h3>
                    {s.hypotheses?.map((h: Data) => (
                      <details key={h.category}>
                        <summary>
                          {h.category} · {h.description} · {h.status}
                        </summary>
                        <pre>{pretty(h)}</pre>
                      </details>
                    ))}
                    <details>
                      <summary>Full draft and verification</summary>
                      <pre>{pretty([r, s.evidence_verification])}</pre>
                    </details>
                  </section>
                </>
              )}
              {tab === "Remediation" &&
                (!p ? (
                  <section>
                    No eligible plan. Check the evidence and investigation
                    status.
                  </section>
                ) : (
                  <>
                    <section>
                      <div className="row">
                        <h3>Capacity patch · v{p.version}</h3>
                        <em>{v?.status}</em>
                      </div>
                      <pre>{p.patch}</pre>
                      <small>SHA-256 · {s.remediation_hash}</small>
                      <p>{p.steps.join(" → ")}</p>
                      <p>
                        Risk · {p.risk}. Rollback · {p.rollback}.
                      </p>
                      <details>
                        <summary>Plan and policy</summary>
                        <pre>{pretty([p, s.policy_results])}</pre>
                      </details>
                    </section>
                    <section>
                      <h3>Validation history</h3>
                      {s.versions?.map(({ plan, result }: Data) => (
                        <details
                          key={plan.version}
                          open={plan.version === p.version}
                        >
                          <summary>
                            v{plan.version} · {plan.pages} pages ·{" "}
                            {result.status} · {result.tests_passed}/
                            {result.tests_total} checks
                          </summary>
                          <p>
                            {result.baseline_metrics.write} →{" "}
                            {result.post_remediation_metrics.write}
                          </p>
                          <pre>{pretty(result)}</pre>
                        </details>
                      ))}
                      <p>
                        Sandbox only. No production execution or verification.
                      </p>
                    </section>
                    {s.status === "review" && (
                      <section>
                        <h3>Engineer review</h3>
                        {v.status === "preview" && (
                          <p>
                            Preview only. Docker validation is required for
                            approval.
                          </p>
                        )}
                        <input
                          placeholder="Review comment"
                          value={comment}
                          onChange={(e) => note(e.target.value)}
                        />
                        <div className="flex gap-2 flex-wrap my-3">
                          <input
                            aria-label="Pages"
                            type="number"
                            min={4}
                            max={256}
                            value={pages}
                            onChange={(e) => edit(+e.target.value)}
                          />
                          <Button
                            variant="outline"
                            disabled={busy}
                            onClick={() => review("edit")}
                          >
                            Edit pages & retest
                          </Button>
                          <Button
                            variant="outline"
                            disabled={busy}
                            onClick={() => review("retest")}
                          >
                            Retest
                          </Button>
                          <Button
                            variant="outline"
                            disabled={busy}
                            onClick={() => review("investigate")}
                          >
                            Investigate further
                          </Button>
                          <Button
                            variant="danger"
                            disabled={busy}
                            onClick={() => review("reject")}
                          >
                            Reject
                          </Button>
                          <Button
                            disabled={busy || v.status !== "passed"}
                            onClick={() => review("approve")}
                          >
                            <CheckCircle2 size={15} />
                            Approve package
                          </Button>
                        </div>
                      </section>
                    )}
                    {s.status === "approved" && (
                      <Button
                        onClick={() =>
                          act(async () => {
                            const link = document.createElement("a");
                            link.href = URL.createObjectURL(
                              new Blob([pretty(await api(path + "/package"))], {
                                type: "application/json",
                              }),
                            );
                            link.download = id + ".json";
                            link.click();
                            setTimeout(
                              () => URL.revokeObjectURL(link.href),
                              1000,
                            );
                          })
                        }
                      >
                        <Download size={16} />
                        Download package
                      </Button>
                    )}
                    {s.status === "approved" &&
                      s.package?.approval?.approval_id && (
                        <Button
                          variant="outline"
                          onClick={() =>
                            act(async () => {
                              const result = await fetch(
                                "/api/" + path + "/archive",
                                {
                                  headers: token
                                    ? { Authorization: "Bearer " + token }
                                    : {},
                                },
                              );
                              if (!result.ok)
                                throw Error("Archive unavailable");
                              const link = document.createElement("a");
                              link.href = URL.createObjectURL(
                                await result.blob(),
                              );
                              link.download = id + "-remediation.zip";
                              link.click();
                              setTimeout(
                                () => URL.revokeObjectURL(link.href),
                                1000,
                              );
                            })
                          }
                        >
                          Download ZIP with PDF
                        </Button>
                      )}
                  </>
                ))}
              {tab === "Activity" && (
                <section>
                  <h3>Workflow</h3>
                  <Trail steps={s.steps} />
                  <h3>Audit trail</h3>
                  <pre>{pretty(s.audit)}</pre>
                  <details>
                    <summary>Tool calls</summary>
                    <pre>{pretty(s.tool_logs)}</pre>
                  </details>
                </section>
              )}
              {tab === "Knowledge" && (
                <section>
                  <h3>Supporting context</h3>
                  <form
                    className="flex gap-2 my-4"
                    onSubmit={(e) => {
                      e.preventDefault();
                      const q = new FormData(e.currentTarget).get("q");
                      act(async () =>
                        found(
                          (
                            await api(
                              "knowledge?q=" + encodeURIComponent(String(q)),
                            )
                          ).hits,
                        ),
                      );
                    }}
                  >
                    <input
                      name="q"
                      required
                      placeholder="Search approved knowledge"
                    />
                    <Button>
                      <BookOpen size={16} />
                      Search
                    </Button>
                  </form>
                  {[...docs, ...(s.historical_context || [])].map((d, i) => (
                    <div className="line" key={i}>
                      <b>{d.title}</b>
                      <p>{d.text}</p>
                      <small>
                        {d.source} · v{d.version}
                      </small>
                    </div>
                  ))}
                </section>
              )}
            </>
          )}
        </main>
      </div>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
