"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api, getToken, openDiPacketHtml, downloadDiPacketPdf } from "@/lib/api";
import CoachHeader from "@/app/_components/CoachHeader";

const GRADES = ["K", "1", "2", "3"];
const GRADE_LABEL = (g: string) => (g === "K" ? "Kindergarten" : `Grade ${g}`);
const GRADE_CEILING: Record<string, string> = {
  PK: "5", K: "5", "1": "20", "2": "100", "3": "1000",
};

// Turn raw fetch/HTTP errors into something a teacher can act on.
function friendly(m: string): string {
  if (!m) return "Something went wrong — please try again.";
  if (/failed to fetch|networkerror|load failed/i.test(m))
    return "Couldn't reach the server — it may be deploying. Wait a minute and try again.";
  if (/^409/.test(m)) return "Not ready yet — give it a moment.";
  return m;
}

function Pm2ReviewInner() {
  const router = useRouter();
  const params = useSearchParams();
  const [me, setMe] = useState<any>(null);
  const [build, setBuild] = useState<any>(null);
  const [grade, setGrade] = useState<string>(params.get("grade") || "K");
  const [scope, setScope] = useState<any>(null);
  const [scopeBusy, setScopeBusy] = useState(false);
  const [err, setErr] = useState("");
  const [numMax, setNumMax] = useState<string>("");
  const [mode, setMode] = useState<"full" | "light" | "focused">("full");

  const [packetId, setPacketId] = useState("");
  const [packet, setPacket] = useState<any>(null);
  const [showFix, setShowFix] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [recent, setRecent] = useState<any[]>([]);

  function loadRecent() {
    api
      .listPackets()
      .then((r: any) =>
        setRecent((r.packets || []).filter((p: any) => p.format === "review"))
      )
      .catch(() => {});
  }

  useEffect(() => {
    if (!getToken()) {
      router.push("/");
      return;
    }
    api.health().then(setBuild).catch(() => setBuild(null));
    api.me().then(setMe).catch((e) => setErr(friendly((e as Error).message)));
    loadRecent();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function reopen(id: string) {
    try {
      const p = await api.getDiPackets(id);
      if (p.status === "ready") {
        setPacketId(id);
        setPacket(p.content);
        setShowFix(false);
        setMsg("");
        setErr("");
      } else if (p.status === "error") {
        setErr(p.error || "That packet failed to generate.");
      } else {
        setMsg("That packet is still generating.");
      }
    } catch (e) {
      setErr(friendly((e as Error).message));
    }
  }

  // Load the scope preview whenever the grade changes.
  useEffect(() => {
    setNumMax(GRADE_CEILING[(grade || "").toUpperCase()] ?? "");
    setScope(null);
    setPacket(null);
    setPacketId("");
    setErr("");
    if (!getToken()) return;
    setScopeBusy(true);
    api
      .reviewScope(grade)
      .then(setScope)
      .catch((e) => setErr(friendly((e as Error).message)))
      .finally(() => setScopeBusy(false));
  }, [grade]);

  async function generate() {
    setBusy(true);
    setPacket(null);
    setErr("");
    setMsg("Starting… the review is written by AI and can take a few minutes.");
    try {
      const nm = numMax.trim() ? parseInt(numMax, 10) : null;
      const r = await api.createReviewPacket(
        grade,
        Number.isFinite(nm as number) ? nm : null,
        mode
      );
      setPacketId(r.packet_id);
      const start = Date.now();
      let done = false;
      for (let i = 0; i < 240; i++) {
        await new Promise((res) => setTimeout(res, 3000));
        const secs = Math.round((Date.now() - start) / 1000);
        let p: any;
        try {
          p = await api.getDiPackets(r.packet_id);
        } catch {
          continue; // transient blip — keep polling
        }
        if (p.status === "ready") {
          setPacket(p.content);
          setMsg("");
          done = true;
          loadRecent();
          break;
        }
        if (p.status === "error") {
          setErr(p.error || "Review generation failed. Please try again.");
          setMsg("");
          done = true;
          break;
        }
        const prog = p?.content?._progress;
        if (prog?.total) {
          setMsg(
            `Writing ${prog.name || "domain"}… (${prog.done} of ${prog.total} ` +
              `domains · ${secs}s). You can leave this open — it appears when ready.`
          );
        } else {
          setMsg(
            `Still generating… (${secs}s). A full cumulative review covers every ` +
              `tested standard, so it usually takes 2–6 minutes. You can leave this ` +
              `open — it will appear when ready.`
          );
        }
      }
      if (!done) {
        setMsg(
          "This is taking longer than usual. The review is still being saved on " +
            "the server — try again in a moment."
        );
      }
    } catch (e) {
      setErr(friendly((e as Error).message));
      setMsg("");
    } finally {
      setBusy(false);
    }
  }

  if (!me) return <div className="p-10 text-gray-500">Loading…</div>;

  const total = scope?.standards_total ?? 0;
  const domains = scope?.domains ?? [];
  const cov = scope?.coverage ?? {};

  return (
    <main className="min-h-screen bg-gray-50/60">
      <CoachHeader me={me} active="" build={build} />
      <div className="max-w-4xl mx-auto p-6 space-y-5">
        <div>
          <a href="/assessments" className="text-sm text-avocado-dark hover:underline">
            ← Assessments
          </a>
          <h1 className="text-xl font-bold text-gray-800 mt-1">
            📘 PM2 Review Packet — {GRADE_LABEL(grade)}
          </h1>
          <p className="text-sm text-gray-500">
            A cumulative review that covers <b>every standard this grade has been
            tested on so far</b> — across the topic tests and FAST — to get students
            ready for the <b>FAST PM2</b> assessment. Weakest domains come first.
            Each standard has a worked example to study, then practice to try, with a
            teacher answer key at the end.
          </p>
        </div>

        {err && (
          <div className="bg-red-50 border border-red-100 text-red-700 rounded-xl p-4 text-sm">
            {err}
          </div>
        )}

        {/* Grade + range picker */}
        <div className="bg-white rounded-2xl border border-gray-100 p-5 flex flex-wrap items-end gap-5">
          <label className="text-sm">
            <span className="block text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">
              Grade
            </span>
            <select
              value={grade}
              onChange={(e) => setGrade(e.target.value)}
              className="border border-gray-200 rounded-lg px-3 py-2 text-sm"
            >
              {GRADES.map((g) => (
                <option key={g} value={g}>
                  {GRADE_LABEL(g)}
                </option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            <span className="block text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">
              Biggest number
            </span>
            <input
              value={numMax}
              onChange={(e) => setNumMax(e.target.value.replace(/[^0-9]/g, ""))}
              inputMode="numeric"
              placeholder="auto"
              className="border border-gray-200 rounded-lg px-3 py-2 text-sm w-28"
            />
            <span className="block text-[11px] text-gray-400 mt-1">
              Caps the numbers used (e.g. K = 5, Grade 1 = 20).
            </span>
          </label>
          <label className="text-sm self-start">
            <span className="block text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">
              Length
            </span>
            <select
              value={mode}
              onChange={(e) => setMode(e.target.value as any)}
              className="border border-gray-200 rounded-lg px-3 py-2 text-sm"
            >
              <option value="full">Full — all standards, full practice</option>
              <option value="light">
                Cover all — shorter (1 each)
              </option>
              <option value="focused">Focused — weakest ~10</option>
            </select>
            <span className="block text-[11px] text-gray-400 mt-1 max-w-[230px]">
              {mode === "light"
                ? "Every standard, one quick problem each + tight layout — covers it all in far fewer pages. Good for a 2-day review."
                : mode === "focused"
                ? "Only the ~10 weakest standards · 2 practice each · tight layout — shortest."
                : "Every standard with a worked example + full practice. The most complete (and longest)."}
            </span>
          </label>
          <button
            onClick={generate}
            disabled={busy || scopeBusy || total === 0}
            className="ml-auto bg-avocado-dark text-white rounded-xl px-5 py-2.5 text-sm font-semibold disabled:opacity-50"
          >
            {busy
              ? "Generating…"
              : mode === "full"
              ? "📘 Generate PM2 Review"
              : "📄 Generate review"}
          </button>
        </div>

        {/* Scope preview */}
        {scopeBusy && (
          <div className="text-sm text-gray-500">Loading the standards tested so far…</div>
        )}
        {!scopeBusy && scope && total === 0 && (
          <div className="bg-amber-50 border border-amber-100 text-amber-800 rounded-xl p-4 text-sm">
            No tested standards found for {GRADE_LABEL(grade)} yet. Upload this
            grade&apos;s topic-test answer keys (and/or a FAST item export) on the
            Assessments page so the review can cover what has been assessed.
          </div>
        )}
        {!scopeBusy && total > 0 && !packet && (
          <div className="bg-white rounded-2xl border border-gray-100 p-5">
            <div className="text-sm font-semibold text-gray-700">
              This review will cover {total} standard(s) across {domains.length}{" "}
              domain(s):
            </div>

            {/* What this is built from — and what it is NOT (coverage/provenance). */}
            <div className="mt-3 rounded-xl border border-gray-100 bg-gray-50 p-3 text-[13px] text-gray-600 space-y-1">
              <div className="font-semibold text-gray-700">What this covers</div>
              <div>
                📝 <b>{cov.topic_test_count ?? 0}</b> topic test
                {cov.topic_test_count === 1 ? "" : "s"} submitted
                {Array.isArray(cov.topic_tests) &&
                  cov.topic_tests.some((t: any) => t.submitted) && (
                    <span className="text-gray-400">
                      {" "}
                      (
                      {cov.topic_tests
                        .filter((t: any) => t.submitted)
                        .map((t: any) => t.topic_code || t.test_name)
                        .filter(Boolean)
                        .join(", ")}
                      )
                    </span>
                  )}
              </div>
              {cov.topic_tests_blueprint_only ? (
                <div className="text-gray-400 text-[12px]">
                  {cov.topic_tests_blueprint_only} more topic test
                  {cov.topic_tests_blueprint_only === 1 ? "" : "s"} set up but not
                  yet submitted — not in this review until results are uploaded
                  {Array.isArray(cov.topic_tests) && (
                    <span>
                      {" "}
                      (
                      {cov.topic_tests
                        .filter((t: any) => !t.submitted)
                        .map((t: any) => t.topic_code || t.test_name)
                        .filter(Boolean)
                        .join(", ")}
                      )
                    </span>
                  )}
                  .
                </div>
              ) : null}
              {cov.fast_present ? (
                <div>
                  📊 <b>FAST</b> benchmark export included
                  {cov.from_fast_only ? (
                    <span className="text-gray-400">
                      {" "}
                      (+{cov.from_fast_only} standard
                      {cov.from_fast_only === 1 ? "" : "s"} only on FAST)
                    </span>
                  ) : null}
                </div>
              ) : (
                <div className="text-amber-700">
                  ⚠ <b>FAST PM1 not included</b> — no FAST benchmark (item-level)
                  export uploaded for this grade, so this review covers the{" "}
                  <b>topic-test standards only</b>.
                </div>
              )}
            </div>

            <div className="mt-3 space-y-3">
              {domains.map((d: any) => (
                <div key={d.strand} className="border border-gray-100 rounded-xl p-3">
                  <div className="text-sm font-semibold text-avocado-dark">
                    {d.name}{" "}
                    <span className="text-gray-400 font-normal">
                      · {d.standards.length} standard(s)
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {d.standards.map((s: any) => (
                      <span
                        key={s.code}
                        title={s.description}
                        className="inline-flex items-center gap-1 text-[12px] rounded-full border px-2 py-0.5 border-gray-200 bg-gray-50"
                      >
                        {s.code}
                        {s.weak_pct != null && (
                          <b
                            className={
                              s.weak_pct < 50
                                ? "text-red-600"
                                : s.weak_pct < 70
                                ? "text-amber-600"
                                : "text-green-700"
                            }
                          >
                            {Math.round(s.weak_pct)}%
                          </b>
                        )}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
            <p className="text-[12px] text-gray-400 mt-3">
              The % is the class average on that standard so far (from topic tests +
              FAST) — lower means weaker, and weaker standards are emphasized first.
            </p>
          </div>
        )}

        {msg && (
          <div className="bg-blue-50 border border-blue-100 text-blue-800 rounded-xl p-4 text-sm">
            {msg}
          </div>
        )}

        {/* Ready — open / download */}
        {packet && (
          <div className="bg-white rounded-2xl border border-gray-100 p-5">
            <div className="text-sm font-semibold text-gray-700">
              ✅ PM2 Review ready — {GRADE_LABEL(grade)} ·{" "}
              {packet.standards_total ?? total} standard(s)
              {packet.number_max ? (
                <>
                  {" "}
                  · numbers <b>0–{packet.number_max}</b>
                </>
              ) : null}
            </div>

            {/* Trust bar: self-check result + classroom-ready approval. */}
            <div className="mt-2 flex flex-wrap items-center gap-2 text-[12px]">
              {packet._qa?.ok ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-green-50 text-green-700 border border-green-100 px-2 py-0.5">
                  ✓ Self-checked — answers match choices, no K-3 decimals
                </span>
              ) : packet._qa ? (
                <span
                  title={(packet._qa.issues || [])
                    .map((i: any) => `${i.slot}: ${i.kind} ${i.detail || ""}`)
                    .join("\n")}
                  className="inline-flex items-center gap-1 rounded-full bg-amber-50 text-amber-800 border border-amber-100 px-2 py-0.5"
                >
                  ⚠ {packet._qa.issues?.length} thing(s) to review — use “Fix a
                  problem”
                </span>
              ) : null}
              {packet._approved ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-avocado/10 text-avocado-dark border border-avocado/30 px-2 py-0.5">
                  ✅ Approved for class
                  {packet._approved.by ? ` · ${packet._approved.by}` : ""}
                </span>
              ) : (
                <button
                  onClick={async () => {
                    try {
                      const r = await api.approvePacket(packetId, true);
                      setPacket({ ...packet, _approved: r.approved });
                    } catch (e) {
                      setErr(friendly((e as Error).message));
                    }
                  }}
                  className="rounded-full border border-gray-200 px-2 py-0.5 text-gray-600 hover:bg-gray-50"
                >
                  Mark classroom-ready
                </button>
              )}
            </div>

            <div className="mt-4 flex flex-wrap gap-3">
              <button
                onClick={() =>
                  openDiPacketHtml(packetId).catch((e) => setErr(friendly((e as Error).message)))
                }
                className="bg-avocado-dark text-white rounded-xl px-4 py-2 text-sm font-semibold"
              >
                👁 Open to print
              </button>
              <button
                onClick={() =>
                  downloadDiPacketPdf(packetId, `PM2-Review-${GRADE_LABEL(grade)}`).catch(
                    (e) => setErr(friendly((e as Error).message))
                  )
                }
                className="border border-gray-200 rounded-xl px-4 py-2 text-sm font-semibold text-gray-700"
              >
                ⬇ Download PDF
              </button>
              <button
                onClick={() => setShowFix((v) => !v)}
                className="border border-gray-200 rounded-xl px-4 py-2 text-sm font-semibold text-avocado-dark"
              >
                ✏️ {showFix ? "Hide problem fixer" : "Fix a problem"}
              </button>
              <button
                onClick={generate}
                disabled={busy}
                className="border border-gray-200 rounded-xl px-4 py-2 text-sm text-gray-600 disabled:opacity-50"
              >
                ↻ Regenerate all
              </button>
            </div>
            {!packet.ai_generated && (
              <p className="text-[12px] text-amber-700 mt-3">
                Note: AI is off, so this packet is a shell. Turn on the AI settings to
                write the full review.
              </p>
            )}
          </div>
        )}

        {packet && showFix && (
          <ProblemFixer
            packet={packet}
            packetId={packetId}
            onChange={(p: any) => setPacket(p)}
          />
        )}

        {/* My packets — reopen a review from before (a long job survives a close). */}
        {recent.length > 0 && (
          <div className="bg-white rounded-2xl border border-gray-100 p-5">
            <div className="text-sm font-semibold text-gray-700 mb-2">
              📚 Your recent reviews
            </div>
            <div className="divide-y divide-gray-100">
              {recent.slice(0, 12).map((p: any) => (
                <div
                  key={p.id}
                  className="flex items-center justify-between gap-3 py-2 text-sm"
                >
                  <div className="min-w-0">
                    <div className="truncate text-gray-800">{p.title}</div>
                    <div className="text-[11px] text-gray-400">
                      {p.created_at ? new Date(p.created_at).toLocaleString() : ""} ·{" "}
                      <span
                        className={
                          p.status === "ready"
                            ? "text-green-700"
                            : p.status === "error"
                            ? "text-red-600"
                            : "text-amber-600"
                        }
                      >
                        {p.status}
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {p.status === "ready" && (
                      <>
                        <button
                          onClick={() => reopen(p.id)}
                          className="text-avocado-dark font-semibold hover:underline"
                        >
                          Open
                        </button>
                        <button
                          onClick={() =>
                            downloadDiPacketPdf(p.id, p.title || "PM2-Review").catch(
                              (e) => setErr(friendly((e as Error).message))
                            )
                          }
                          className="text-gray-500 hover:underline"
                        >
                          PDF
                        </button>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </main>
  );
}

// Lists every problem in a review packet and lets a teacher fix ONE — edit the
// wording/answer/choices, or reroll it with AI — without regenerating the packet.
function ProblemFixer({ packet, packetId, onChange }: any) {
  const domains = packet?.domains ?? [];
  function setItem(ref: any, item: any) {
    const p = JSON.parse(JSON.stringify(packet));
    const s = p.domains[ref.domain].standards[ref.standard];
    if (ref.slot === "worked") s.worked = item;
    else s.practice[ref.index] = item;
    onChange(p);
  }
  return (
    <div className="bg-white rounded-2xl border border-gray-100 p-5 space-y-4">
      <div className="text-sm text-gray-500">
        Fix a single problem — edit the wording/answer, or reroll it with AI — then{" "}
        <b>Open to print</b> again. The rest of the packet stays exactly as it is.
      </div>
      {domains.map((d: any, di: number) => (
        <div key={di} className="space-y-3">
          <div className="text-xs font-semibold uppercase tracking-wide text-gray-400">
            {d.name}
          </div>
          {(d.standards ?? []).map((s: any, si: number) => (
            <div key={si} className="border border-gray-100 rounded-xl p-3 space-y-2">
              <div className="text-sm font-mono font-bold text-avocado-dark">
                {s.code}
                <span className="font-sans font-normal text-gray-400">
                  {" "}
                  · {s.description}
                </span>
              </div>
              {s.worked && (
                <ProblemCard
                  label="Worked example"
                  slot="worked"
                  item={s.worked}
                  packetId={packetId}
                  refObj={{ domain: di, standard: si, slot: "worked" }}
                  onItem={(it: any) =>
                    setItem({ domain: di, standard: si, slot: "worked" }, it)
                  }
                />
              )}
              {(s.practice ?? []).map((p: any, pi: number) => (
                <ProblemCard
                  key={pi}
                  label={`Practice ${pi + 1}`}
                  slot="practice"
                  item={p}
                  packetId={packetId}
                  refObj={{ domain: di, standard: si, slot: "practice", index: pi }}
                  onItem={(it: any) =>
                    setItem(
                      { domain: di, standard: si, slot: "practice", index: pi },
                      it
                    )
                  }
                />
              ))}
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

function ProblemCard({ label, slot, item, packetId, refObj, onItem }: any) {
  const [text, setText] = useState(item.text ?? item.problem ?? "");
  const [answer, setAnswer] = useState(item.answer ?? "");
  const [choices, setChoices] = useState<string[]>(item.choices ?? []);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  useEffect(() => {
    setText(item.text ?? item.problem ?? "");
    setAnswer(item.answer ?? "");
    setChoices(item.choices ?? []);
    setMsg("");
  }, [item]);

  async function save() {
    setBusy("save");
    setMsg("");
    try {
      const patch: any = { answer };
      patch[slot === "worked" ? "problem" : "text"] = text;
      if (choices.length) patch.choices = choices;
      const r = await api.editReviewProblem(packetId, refObj, patch);
      onItem(r.item);
      setMsg("Saved ✓");
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  async function reroll() {
    setBusy("reroll");
    setMsg("");
    try {
      const r = await api.regenerateReviewProblem(packetId, refObj);
      onItem(r.item);
      setMsg("Rerolled ✓");
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  return (
    <div className="rounded-lg border border-gray-100 bg-gray-50 p-3 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-gray-400">
          {label}
          {item.model ? ` · ${item.model}` : ""}
          {item.edited ? " · edited" : ""}
        </span>
        <button
          onClick={reroll}
          disabled={!!busy}
          className="text-xs font-semibold text-avocado-dark disabled:opacity-50"
        >
          {busy === "reroll" ? "Rerolling…" : "🔄 Reroll with AI"}
        </button>
      </div>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={2}
        className="w-full text-sm border border-gray-200 rounded-lg px-2 py-1"
      />
      {choices.length > 0 && (
        <div className="space-y-1">
          {choices.map((c, i) => (
            <input
              key={i}
              value={c}
              onChange={(e) =>
                setChoices(choices.map((x, j) => (j === i ? e.target.value : x)))
              }
              className="w-full text-sm border border-gray-200 rounded-lg px-2 py-1"
            />
          ))}
        </div>
      )}
      <div className="flex items-center gap-2">
        <label className="text-[11px] text-gray-500 shrink-0">Answer (key)</label>
        <input
          value={answer}
          onChange={(e) => setAnswer(e.target.value)}
          className="flex-1 text-sm border border-gray-200 rounded-lg px-2 py-1"
        />
        <button
          onClick={save}
          disabled={!!busy}
          className="bg-avocado-dark text-white rounded-lg px-3 py-1 text-xs font-semibold disabled:opacity-50"
        >
          {busy === "save" ? "Saving…" : "Save"}
        </button>
      </div>
      {msg && <div className="text-[11px] text-gray-500">{msg}</div>}
    </div>
  );
}

export default function Pm2ReviewPage() {
  return (
    <Suspense fallback={<div className="p-10 text-gray-500">Loading…</div>}>
      <Pm2ReviewInner />
    </Suspense>
  );
}
