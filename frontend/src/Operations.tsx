import { useState, useEffect } from "react";
import { Button } from "./components/ui/button";
import { ReactFlow, Background } from "@xyflow/react";
type Data = Record<string, any>;
type Api = (path: string, data?: Data) => Promise<any>;
export function Operations({
  api,
  pick,
}: {
  api: Api;
  pick: (i: string) => void;
}) {
  const [error, msg] = useState(""),
    [stats, show] = useState<Data>(),
    [routes, connect] = useState<Data>(),
    [docs, setDocs] = useState<Data[]>([]),
    [results, find] = useState<Data>(),
    [busy, setBusy] = useState(false);
  async function refresh() {
    const [a, d] = await Promise.all([
      api("analytics"),
      api("knowledge/documents"),
    ]);
    show(a);
    setDocs(d);
    try {
      connect(await api("integrations"));
    } catch {
      connect(undefined);
    }
  }
  useEffect(() => {
    refresh().catch((e) => msg(String(e)));
  }, []);
  async function act(fn: () => Promise<string>) {
    setBusy(true);
    try {
      msg(await fn());
      await refresh();
    } catch (e) {
      msg(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div className="row">
        <h1>Operations</h1>
        <Button variant="outline" onClick={() => act(async () => "Updated")}>
          Refresh
        </Button>
      </div>
      {error && <p role="status">{error}</p>}
      {stats && (
        <section>
          <h3>Incident activity</h3>
          <p>
            {stats.synthetic} synthetic · {stats.live} live alerts · All times
            in seconds
          </p>
          <div className="grid sm:grid-cols-3 gap-4">
            {Object.entries({
              ...stats.statuses,
              "Mean first investigation": stats.investigation_seconds,
              "Mean draft time": stats.draft_seconds,
              "Sandbox pass rate": stats.pass_rate,
              "Approval rate": stats.approval_rate,
            }).map(([name, x]) => (
              <div className="rounded-lg bg-slate-100 p-3" key={name}>
                <small>{name}</small>
                <h2>{String(x ?? "—")}</h2>
              </div>
            ))}
          </div>
          <p>
            {Object.entries(stats.severity)
              .map(([k, v]) => k + " " + v)
              .join(" · ")}
          </p>
          <details>
            <summary>Daily alert trend · UTC</summary>
            {Object.entries(stats.trends).map(([day, n]) => (
              <div className="line" key={day}>
                {day}{" "}
                <meter
                  min="0"
                  max={stats.synthetic + stats.live}
                  value={Number(n)}
                />{" "}
                {String(n)}
              </div>
            ))}
          </details>
        </section>
      )}
      <section>
        <h3>Investigate a monitored service</h3>
        <p>
          Requires an authorized read-only host. This form does not use
          fixtures.
        </p>
        <form
          className="grid sm:grid-cols-2 gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            const data = Object.fromEntries(new FormData(e.currentTarget));
            act(async () => {
              const res = await api("incidents", {
                ...data,
                timestamp: new Date().toISOString(),
                event_id: crypto.randomUUID(),
              });
              pick(res.id);
              return "Queued";
            });
          }}
        >
          {["host", "service", "summary"].map((k) => (
            <input key={k} name={k} placeholder={k} aria-label={k} required />
          ))}
          <select aria-label="Severity" name="severity">
            {["high", "critical", "medium", "low"].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <Button disabled={busy}>Investigate</Button>
        </form>
      </section>
      <section>
        <h3>Search approved knowledge</h3>
        <form
          className="flex gap-2 my-3"
          onSubmit={(e) => {
            e.preventDefault();
            const q = new FormData(e.currentTarget).get("query");
            act(async () => {
              find(await api("knowledge?q=" + encodeURIComponent(String(q))));
              return "Search complete";
            });
          }}
        >
          <input
            name="query"
            placeholder="Search terms or incident ID"
            required
          />
          <Button>Search</Button>
        </form>
        {results && (
          <>
            <p>
              {results.strategy} · {results.tries} attempts ·{" "}
              {results.hits.length} chunks
            </p>
            {results.hits.map((h: Data) => (
              <details key={h.ref}>
                <summary>
                  {h.title} · {h.source} · v{h.version}
                </summary>
                <p>{h.text}</p>
                <pre>{JSON.stringify(h, null, 2)}</pre>
              </details>
            ))}
            <details>
              <summary>Ranking and relevance</summary>
              <pre>{JSON.stringify(results.trace, null, 2)}</pre>
            </details>
          </>
        )}
      </section>
      <section>
        <h3>Knowledge library</h3>
        <p>Curators can publish a new version or reindex approved content.</p>
        <form
          className="grid sm:grid-cols-2 gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            const file = form.get("file") as File;
            act(async () => {
              if (file.size > 60000) throw Error("Text file exceeds 60 KB");
              const outcome = await api("knowledge", {
                title: form.get("title"),
                source: file.name,
                text: await file.text(),
                kind: form.get("kind"),
                version: Number(form.get("version")),
                approved: form.has("approved"),
                readers: String(form.get("readers"))
                  .split(",")
                  .map((x) => x.trim())
                  .filter(Boolean),
              });
              return (
                "Stored · " +
                outcome.chunks +
                " chunks · " +
                outcome.embedded +
                " embeddings"
              );
            });
          }}
        >
          <input required name="title" placeholder="Document title" />
          <input required name="file" type="file" accept=".txt,.md,.json" />
          <select aria-label="Kind" name="kind">
            {[
              "runbook",
              "incident",
              "documentation",
              "ticket",
              "sop",
              "validation",
            ].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <input
            type="number"
            name="version"
            aria-label="Version"
            min="1"
            defaultValue="1"
          />
          <input name="readers" placeholder="Reader IDs, comma separated" />
          <label>
            <input style={{ width: "auto" }} name="approved" type="checkbox" />{" "}
            Approved for retrieval
          </label>
          <p>Leave readers empty for tenant-wide access.</p>
          <Button disabled={busy}>Upload version</Button>
        </form>
        {docs.map((d) => (
          <div className="row line" key={d.id}>
            <span>
              {d.title} · v{d.version} · {d.approved ? "Approved" : "Draft"}
            </span>
            {d.approved && (
              <Button
                disabled={busy}
                variant="outline"
                onClick={() =>
                  act(async () => {
                    const out = await api(
                      "knowledge/documents/" + d.id + "/reindex",
                      {},
                    );
                    return out.embedded + " of " + out.chunks + " embedded";
                  })
                }
              >
                Reindex
              </Button>
            )}
          </div>
        ))}
      </section>
      {routes && (
        <section>
          <h3>Integration settings</h3>
          <p>
            Scope is limited to hosts provisioned by the operator. Health uses
            the last live call only.
          </p>
          {routes.services.map((x: Data) => (
            <form
              key={x.name + JSON.stringify(x.hosts)}
              onSubmit={(e) => {
                e.preventDefault();
                const data = new FormData(e.currentTarget);
                act(async () => {
                  await api("integrations/" + x.name, {
                    enabled: data.has("enabled"),
                    hosts: data.getAll("hosts"),
                  });
                  return "Integration updated";
                });
              }}
            >
              <div className="line">
                <b>{x.name}</b> ·{" "}
                {x.configured
                  ? x.credential_present
                    ? "Credential configured"
                    : "Missing credential"
                  : "Unconfigured"}{" "}
                · {x.last?.status ?? "No live check"}
                <small> {x.tool}</small>
              </div>
              {x.configured && (
                <div className="flex gap-3 items-center flex-wrap">
                  {["enabled", ...x.available].map((h) => (
                    <label key={h}>
                      <input
                        type="checkbox"
                        name={h === "enabled" ? h : "hosts"}
                        value={h}
                        defaultChecked={
                          h === "enabled" ? x.enabled : x.hosts.includes(h)
                        }
                        style={{ width: "auto" }}
                      />{" "}
                      {h}
                    </label>
                  ))}
                  <Button disabled={busy}>Save scope</Button>
                </div>
              )}
            </form>
          ))}
          <p>
            {routes.database} · {routes.model} · {routes.provider} /{" "}
            {routes.embedding} · Reranker {routes.reranker} · Sandbox{" "}
            {routes.sandbox}
          </p>
        </section>
      )}
    </>
  );
}

export function Diagram({ state }: { state: Data }) {
  const [focus, select] = useState<Data>();
  const items = (state.hypotheses || []) as Data[];
  const nodes = items.map((h, i) => ({
    id: String(i),
    position: { x: (i % 4) * 195, y: i < 4 ? 0 : 210 },
    data: { label: h.category + " · " + h.status },
    style: {
      borderColor: h.status === "supported" ? "teal" : "#b9c9dc",
      width: 175,
    },
  }));
  const links = nodes.map((n) => ({
    id: "h" + n.id,
    source: n.id,
    target: "effect",
  }));
  return (
    <section>
      <h3>Fishbone · select a category</h3>
      <div style={{ height: 285 }}>
        <ReactFlow
          fitView
          nodes={[
            ...nodes,
            {
              id: "effect",
              position: { x: 290, y: 110 },
              data: { label: state.rca_report.assessment },
            },
          ]}
          edges={links}
          onNodeClick={(_, n) => select(items[Number(n.id)])}
        >
          <Background />
        </ReactFlow>
      </div>
      {focus && <pre>{JSON.stringify(focus, null, 2)}</pre>}
      <h3>Service dependencies</h3>
      {state.dependency_graph?.map(([a, b]: string[]) => (
        <p key={a + b}>
          {a} → {b}
        </p>
      ))}
      <details>
        <summary>Draft history</summary>
        <pre>{JSON.stringify(state.reports, null, 2)}</pre>
      </details>
    </section>
  );
}
