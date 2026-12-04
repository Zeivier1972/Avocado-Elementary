"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  api,
  getToken,
  getSharedGrade,
  setSharedGrade,
} from "@/lib/api";
import DataSubnav from "@/app/_components/DataSubnav";
import CoachHeader from "@/app/_components/CoachHeader";

const GRADES = ["K", "1", "2", "3"];
const PM = ["PM1", "PM2", "PM3"];

export default function ReportsPage() {
  const router = useRouter();
  const [me, setMe] = useState<any>(null);
  const [build, setBuild] = useState<any>(null);
  const [grade, setGrade] = useState(getSharedGrade());
  useEffect(() => setSharedGrade(grade), [grade]);
  const [report, setReport] = useState<any>(null);
  const [fast, setFast] = useState<any>(null);
  const [period, setPeriod] = useState("PM1");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [mode, setMode] = useState<"grade" | "teacher">("grade");
  const [teacherList, setTeacherList] = useState<any[]>([]);
  const [teacherDiag, setTeacherDiag] = useState<any>(null);
  const [teacherRep, setTeacherRep] = useState<any>(null);

  async function loadTeachers() {
    try {
      const r = await api.teachers();
      setTeacherList(r.teachers || []);
      setTeacherDiag(r.diagnostics || null);
    } catch {
      /* ignore */
    }
  }

  async function openTeacher(id: string) {
    setTeacherRep(null);
    try {
      setTeacherRep(await api.teacherReport(id));
    } catch {
      /* ignore */
    }
  }

  const [relinkMsg, setRelinkMsg] = useState("");
  const [relinking, setRelinking] = useState(false);
  async function doRelink() {
    setRelinking(true);
    setRelinkMsg("");
    try {
      const r = await api.relinkTopicResults();
      const zero = r.tests_with_no_matches || [];
      let m = `Repaired — ${r.total_linked} student scores re-linked across ${
        (r.tests || []).length
      } tests.`;
      if (zero.length) {
        m += ` ${zero.length} test(s) still match no roster students: ${zero
          .map((t: any) => `${t.grade} ${t.topic_code}`)
          .join(", ")} — check those students' names/IDs against the roster.`;
      }
      setRelinkMsg(m);
      await load(grade);
    } catch (e) {
      setRelinkMsg((e as Error).message || "Repair failed");
    } finally {
      setRelinking(false);
    }
  }

  async function load(g: string, p = period) {
    setReport(null);
    setFast(null);
    try {
      const [rep, fa] = await Promise.all([
        api.gradeReport(g),
        api.fastAnalysis(g, "MATH", p).catch(() => null),
      ]);
      setReport(rep);
      setFast(fa);
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    if (!getToken()) {
      router.push("/");
      return;
    }
    api.health().then(setBuild).catch(() => setBuild(null));
    api
      .me()
      .then((u) => {
        setMe(u);
        return load(grade);
      })
      .catch(() => router.push("/"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function onImport(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setMsg("");
    try {
      const form = new FormData();
      form.append("file", file);
      const r = await api.importExcel(form);
      const warn =
        r.warnings && r.warnings.length
          ? "  ⚠ " + r.warnings.join("  ⚠ ")
          : "";
      setMsg(
        `Imported: ${r.students_created} new / ${r.students_updated} updated students · ` +
          `${r.assessments_created + r.assessments_updated} assessments` +
          warn
      );
      await load(grade);
    } catch (err) {
      setMsg("Import failed: " + (err as Error).message);
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  }

  if (!me) return <div className="p-10 text-gray-500">Loading…</div>;

  return (
    <main className="min-h-screen">
      <CoachHeader me={me} active="/reports" build={build} />

      <div className="max-w-6xl mx-auto p-6">
        <DataSubnav active="/reports" />
        {/* Import area */}
        <div className="bg-white rounded-xl border border-gray-100 p-4 mb-4 flex flex-wrap items-center gap-4">
          <div className="flex-1 min-w-[220px]">
            <div className="text-sm font-semibold text-gray-700">
              Import assessment data
            </div>
            <div className="text-xs text-gray-500">
              Class Lists &amp; Topic Tracker (.xlsx), FAST item export (.xls),
              and i-Ready Diagnostic (.csv) all load automatically — FAST PM1/2/3,
              iReady AP1/2/3, and Topic assessments.
            </div>
          </div>
          <label className="inline-block bg-gray-800 hover:bg-black text-white text-sm font-semibold rounded-lg px-3 py-2 cursor-pointer">
            {busy ? "Importing…" : "Upload data file ⬆"}
            <input
              type="file"
              accept=".xlsx,.xls,.csv"
              onChange={onImport}
              className="hidden"
              disabled={busy}
            />
          </label>
          <button
            onClick={async () => {
              if (
                !confirm(
                  "Clear ALL imported students, teachers, classes, and assessment data so you can re-import a clean roster? (Standards, pacing, and logins are kept.)"
                )
              )
                return;
              setBusy(true);
              setMsg("");
              try {
                const r = await api.resetRoster();
                setMsg(
                  `Cleared: ${r.deleted.students} students, ${r.deleted.teachers} teachers, ${r.deleted.assessments} assessments.`
                );
                setTeacherList([]);
                setTeacherRep(null);
                await load(grade);
              } catch (err) {
                setMsg("Reset failed: " + (err as Error).message);
              } finally {
                setBusy(false);
              }
            }}
            className="text-xs text-red-500 hover:text-red-700 underline"
          >
            Reset roster data
          </button>
          {msg && <div className="w-full text-xs text-gray-600">{msg}</div>}
        </div>

        {/* View mode toggle */}
        <div className="flex gap-2 mb-4">
          <button
            onClick={() => setMode("grade")}
            className={`px-4 py-2 rounded-lg text-sm font-semibold border ${
              mode === "grade"
                ? "bg-avocado-dark text-white border-avocado-dark"
                : "bg-white text-gray-600 border-gray-200"
            }`}
          >
            By Grade
          </button>
          <button
            onClick={() => {
              setMode("teacher");
              if (teacherList.length === 0) loadTeachers();
            }}
            className={`px-4 py-2 rounded-lg text-sm font-semibold border ${
              mode === "teacher"
                ? "bg-avocado-dark text-white border-avocado-dark"
                : "bg-white text-gray-600 border-gray-200"
            }`}
          >
            By Teacher
          </button>
        </div>

        {mode === "teacher" && (
          <TeacherView
            teachers={teacherList}
            diagnostics={teacherDiag}
            report={teacherRep}
            onOpen={openTeacher}
          />
        )}

        {/* Grade tabs */}
        {mode === "grade" && (
        <>
        <div className="flex gap-2 mb-4">
          {GRADES.map((g) => (
            <button
              key={g}
              onClick={() => {
                setGrade(g);
                load(g);
              }}
              className={`px-4 py-2 rounded-lg text-sm font-semibold border ${
                grade === g
                  ? "bg-avocado text-white border-avocado"
                  : "bg-white text-gray-600 border-gray-200 hover:border-avocado"
              }`}
            >
              {g === "K" ? "Kindergarten" : `Grade ${g}`}
            </button>
          ))}
        </div>

        {/* FAST item analysis */}
        {fast && fast.has_data && (
          <div className="mb-6">
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-lg font-bold text-gray-800">
                FAST Math Item Analysis
              </h2>
              <div className="flex gap-1">
                {["PM1", "PM2", "PM3"].map((p) => (
                  <button
                    key={p}
                    onClick={() => {
                      setPeriod(p);
                      load(grade, p);
                    }}
                    className={`px-3 py-1 rounded text-sm font-semibold border ${
                      period === p
                        ? "bg-avocado text-white border-avocado"
                        : "bg-white text-gray-600 border-gray-200"
                    }`}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>
            <FastAnalysis fast={fast} />
          </div>
        )}

        {!report && <div className="text-gray-400">Loading report…</div>}

        {report && (
          <div className="space-y-4">
            <div className="text-sm text-gray-500">
              {report.students} students in{" "}
              {grade === "K" ? "Kindergarten" : `Grade ${grade}`}
            </div>

            <div className="grid md:grid-cols-2 gap-4">
              <ProficiencyCard title="FAST Math — % Proficient (Level 3+)" data={report.fast_math} />
              <ProficiencyCard title="FAST ELA — % Proficient (Level 3+)" data={report.fast_ela} />
            </div>

            {report.roster?.length > 0 && (
              <Card title={`Students in ${grade === "K" ? "Kindergarten" : `Grade ${grade}`} (${report.roster.length})`}>
                <div className="overflow-x-auto max-h-[520px] overflow-y-auto">
                  <table className="w-full text-sm">
                    <thead className="sticky top-0 bg-white">
                      <tr className="text-left text-[11px] uppercase tracking-wide text-gray-500 bg-gray-50/80 border-b border-gray-100">
                        <th className="py-1">Student</th>
                        <th className="py-1">Homeroom Teacher</th>
                        <th className="py-1">FAST Math</th>
                        <th className="py-1">Topic Avg</th>
                        <th className="py-1">Flags</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.roster.map((s: any) => (
                        <tr key={s.student_id} className="border-b border-gray-50 last:border-0 hover:bg-avocado/5 transition-colors">
                          <td className="py-1 font-medium">{s.name}</td>
                          <td className="py-1 text-gray-500">{s.teacher || "—"}</td>
                          <td className="py-1">
                            {s.fast_math_level != null ? (
                              <span className={s.fast_math_level < 3 ? "text-red-600 font-semibold" : "text-green-700 font-semibold"}>
                                L{s.fast_math_level}
                              </span>
                            ) : (
                              <span className="text-gray-300">—</span>
                            )}
                          </td>
                          <td className="py-1">
                            {s.topic_avg != null ? `${s.topic_avg}%` : <span className="text-gray-300">—</span>}
                          </td>
                          <td className="py-1">
                            <span className="flex gap-1">
                              {s.ell && (
                                <span className="text-[10px] bg-blue-50 text-blue-600 rounded px-1">ELL</span>
                              )}
                              {s.ese && (
                                <span className="text-[10px] bg-purple-50 text-purple-600 rounded px-1">ESE</span>
                              )}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
            )}

            {Object.keys(report.topic_assessments || {}).length > 0 && (
              <Card title="Math Topic Assessments — class average %">
                <div className="flex flex-wrap gap-2">
                  {Object.entries(report.topic_assessments).map(
                    ([tp, v]: any) => (
                      <div
                        key={tp}
                        className="border border-gray-100 rounded-lg px-3 py-2 text-center min-w-[70px]"
                      >
                        <div className="text-xs text-gray-500">
                          {tp.replace("TP", "Topic ")}
                        </div>
                        <div
                          className={`text-lg font-bold ${
                            v.avg_pct >= 69
                              ? "text-green-600"
                              : v.avg_pct >= 50
                              ? "text-yellow-600"
                              : "text-red-600"
                          }`}
                        >
                          {v.avg_pct}%
                        </div>
                      </div>
                    )
                  )}
                </div>
                <div className="mt-3 flex items-center gap-3 flex-wrap">
                  <button
                    onClick={doRelink}
                    disabled={relinking}
                    className="text-xs border border-gray-200 rounded-lg px-3 py-1.5 hover:bg-gray-50 disabled:opacity-50"
                    title="Re-match every topic test's results to the current roster so nothing is missing"
                  >
                    {relinking ? "Repairing…" : "↻ Repair topic links"}
                  </button>
                  <span className="text-[11px] text-gray-400">
                    Averages come straight from each uploaded test. Use repair if
                    a topic&apos;s per-student scores are missing below.
                  </span>
                </div>
                {relinkMsg && (
                  <div className="mt-2 text-xs text-gray-600">{relinkMsg}</div>
                )}
              </Card>
            )}

            <Card
              title={`Watchlist — students below proficiency (${report.watchlist_count})`}
            >
              {report.watchlist.length === 0 ? (
                <p className="text-sm text-gray-400">
                  No assessment data yet for this grade.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="text-left text-[11px] uppercase tracking-wide text-gray-500 bg-gray-50/80 border-b border-gray-100">
                        <th className="py-1">Student</th>
                        <th className="py-1">FAST Math Level</th>
                        <th className="py-1">Topic Avg</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.watchlist.map((s: any) => (
                        <tr key={s.student_id} className="border-b border-gray-50 last:border-0 hover:bg-avocado/5 transition-colors">
                          <td className="py-1">{s.name}</td>
                          <td className="py-1">
                            {s.fast_math_level != null ? (
                              <span
                                className={
                                  s.fast_math_level < 3
                                    ? "text-red-600 font-semibold"
                                    : ""
                                }
                              >
                                {s.fast_math_level}
                              </span>
                            ) : (
                              "—"
                            )}
                          </td>
                          <td className="py-1">
                            {s.topic_avg != null ? `${s.topic_avg}%` : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          </div>
        )}
        </>
        )}
      </div>
    </main>
  );
}

function TeacherView({
  teachers,
  diagnostics,
  report,
  onOpen,
}: {
  teachers: any[];
  diagnostics: any;
  report: any;
  onOpen: (id: string) => void;
}) {
  const [gf, setGf] = useState<string>("ALL");
  // Grade options come from the teachers actually loaded, so the dropdown only
  // ever lists grades that exist (K, 1, 2, 3 — or whatever the rosters hold).
  const gradeOpts = Array.from(
    new Set(teachers.flatMap((t) => (t.grades || []).filter(Boolean)))
  ).sort();
  const shown =
    gf === "ALL"
      ? teachers
      : teachers.filter((t) => (t.grades || []).includes(gf));
  return (
    <div className="space-y-4">
      <Card
        title={`Teachers${
          gf === "ALL" ? "" : ` · Grade ${gf}`
        } (${shown.length})`}
        action={
          gradeOpts.length > 1 ? (
            <select
              value={gf}
              onChange={(e) => setGf(e.target.value)}
              className="shrink-0 text-xs rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-gray-700"
            >
              <option value="ALL">All grades</option>
              {gradeOpts.map((g) => (
                <option key={g} value={g}>
                  Grade {g}
                </option>
              ))}
            </select>
          ) : undefined
        }
      >
        {teachers.length === 0 ? (
          <div className="text-sm text-gray-500 space-y-1">
            <p>
              {diagnostics?.message ||
                "No teachers linked yet. Upload the Class Lists (or student roster CSV) to establish teacher rosters."}
            </p>
            {diagnostics && (
              <p className="text-xs text-gray-400">
                Loaded: {diagnostics.total_teachers} teachers ·{" "}
                {diagnostics.total_classes} classes ·{" "}
                {diagnostics.total_enrollments} enrollments.
              </p>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wide text-gray-500 bg-gray-50/80 border-b border-gray-100">
                  <th className="py-1">Teacher</th>
                  <th className="py-1">Grade</th>
                  <th className="py-1">Students</th>
                  <th className="py-1">FAST Math % L3+</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {shown.length === 0 && (
                  <tr>
                    <td colSpan={5} className="py-3 text-center text-gray-400">
                      No teachers in Grade {gf}.
                    </td>
                  </tr>
                )}
                {shown.map((t) => (
                  <tr key={t.teacher_id} className="border-b border-gray-50 last:border-0 hover:bg-avocado/5 transition-colors">
                    <td className="py-1 font-medium">{t.name}</td>
                    <td className="py-1 text-gray-500">
                      {t.grades.filter(Boolean).join(", ")}
                    </td>
                    <td className="py-1">{t.students}</td>
                    <td className="py-1">
                      {t.pct_level_3_plus != null ? (
                        <span
                          className={
                            t.pct_level_3_plus >= 50
                              ? "text-green-600 font-semibold"
                              : "text-red-600 font-semibold"
                          }
                        >
                          {t.pct_level_3_plus}%
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="py-1 text-right">
                      <button
                        onClick={() => onOpen(t.teacher_id)}
                        className="text-avocado-dark font-semibold hover:underline"
                      >
                        View roster →
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {report && (
        <Card
          title={`${report.teacher} — ${report.students} students · ${report.pct_level_3_plus}% Level 3+`}
          className="print-isolate print-landscape"
          action={
            <button
              onClick={() => window.print()}
              className="no-print shrink-0 text-xs font-semibold rounded-lg border border-avocado/40 text-avocado-dark px-3 py-1.5 hover:bg-avocado/10"
            >
              🖨 Print for data chat
            </button>
          }
        >
          <p className="text-xs text-gray-400 mb-2">
            Combined tracker — FAST ELA &amp; Math, iReady ELA &amp; Math, and all
            Topic assessments. Green = Level 3+; lowest 25% flagged.
          </p>
          <div className="overflow-x-auto">
            <table className="text-xs whitespace-nowrap">
              <thead>
                <tr className="text-gray-500 border-b border-gray-200">
                  <th className="py-1 px-2 text-left sticky left-0 bg-white">Student</th>
                  <th className="px-1 text-center border-l" colSpan={3}>FAST ELA</th>
                  <th className="px-1 text-center border-l" colSpan={3}>FAST Math</th>
                  <th className="px-1 text-center border-l" colSpan={2}>iReady ELA</th>
                  <th className="px-1 text-center border-l" colSpan={2}>iReady Math</th>
                  {report.topic_columns.length > 0 && (
                    <th className="px-1 text-center border-l" colSpan={report.topic_columns.length}>
                      Topic Assessments
                    </th>
                  )}
                  <th className="px-1 text-center border-l">Avg</th>
                  <th className="px-1 text-center border-l">Flags</th>
                </tr>
                <tr className="text-[10px] text-gray-400 border-b border-gray-100">
                  <th className="sticky left-0 bg-white"></th>
                  <th className="px-1 border-l">PM1</th><th className="px-1">PM2</th><th className="px-1">PM3</th>
                  <th className="px-1 border-l">PM1</th><th className="px-1">PM2</th><th className="px-1">PM3</th>
                  <th className="px-1 border-l">AP1</th><th className="px-1">AP2</th>
                  <th className="px-1 border-l">AP1</th><th className="px-1">AP2</th>
                  {report.topic_columns.map((t: string) => (
                    <th key={t} className="px-1 border-l">{t.replace("TP", "")}</th>
                  ))}
                  <th className="px-1 border-l"></th>
                  <th className="px-1 border-l"></th>
                </tr>
              </thead>
              <tbody>
                {report.roster.map((r: any) => (
                  <tr key={r.student_id} className="border-b border-gray-50 last:border-0 hover:bg-avocado/5 transition-colors">
                    <td className="py-1 px-2 text-left sticky left-0 bg-white">
                      {r.name}
                      {r.ell && <span className="ml-1 text-[9px] text-blue-500">ELL{r.ell}</span>}
                      {r.ese && <span className="ml-1 text-[9px] text-purple-500">ESE</span>}
                    </td>
                    <Lvl v={r.fast_ela?.PM1} bl /><Lvl v={r.fast_ela?.PM2} /><Lvl v={r.fast_ela?.PM3} />
                    <Lvl v={r.fast_math?.PM1} bl /><Lvl v={r.fast_math?.PM2} /><Lvl v={r.fast_math?.PM3} />
                    <Ir v={r.iready_ela?.AP1} bl /><Ir v={r.iready_ela?.AP2} />
                    <Ir v={r.iready_math?.AP1} bl /><Ir v={r.iready_math?.AP2} />
                    {report.topic_columns.map((t: string) => (
                      <Pct key={t} v={r.topics?.[t]} bl />
                    ))}
                    <td className="px-1 text-center font-semibold border-l">
                      {r.topic_avg != null ? `${r.topic_avg}%` : "—"}
                    </td>
                    <td className="px-1 text-center border-l">
                      {r.on_track ? "✅" : "🔴"}
                      {r.l25 && <span className="ml-0.5 text-[9px] text-orange-600">L25</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}

function Lvl({ v, bl }: { v: any; bl?: boolean }) {
  const isLevel = typeof v === "number" && v >= 1 && v <= 5;
  return (
    <td className={`px-1 text-center ${bl ? "border-l" : ""}`}>
      {v == null ? (
        <span className="text-gray-300">·</span>
      ) : (
        <span
          className={
            isLevel
              ? v >= 3
                ? "text-green-600 font-semibold"
                : "text-red-600 font-semibold"
              : "text-gray-600"
          }
        >
          {v}
        </span>
      )}
    </td>
  );
}

// iReady placement level (1 = on/above grade, 2-3 = below); no proficiency color.
function Ir({ v, bl }: { v: any; bl?: boolean }) {
  return (
    <td className={`px-1 text-center text-gray-600 ${bl ? "border-l" : ""}`}>
      {v == null ? <span className="text-gray-300">·</span> : v}
    </td>
  );
}

function Pct({ v, bl }: { v: any; bl?: boolean }) {
  return (
    <td className={`px-1 text-center ${bl ? "border-l" : ""}`}>
      {v == null ? (
        <span className="text-gray-300">·</span>
      ) : (
        <span
          className={
            v >= 69 ? "text-green-600" : v >= 50 ? "text-yellow-600" : "text-red-600"
          }
        >
          {v}
        </span>
      )}
    </td>
  );
}

function FastAnalysis({ fast }: { fast: any }) {
  const o = fast.overall;
  const dist = o.level_distribution || {};
  const maxD = Math.max(1, ...Object.values(dist).map((n: any) => n));
  return (
    <div className="space-y-4">
      {/* Goal banner: Level 3+ in BOTH FAST and i-Ready */}
      <div className="bg-avocado-dark text-white rounded-2xl p-5 grid grid-cols-3 gap-4 text-center">
        <div>
          <div className="text-xs opacity-80">FAST Math Level 3+</div>
          <div className="text-3xl font-bold">{o.pct_level_3_plus}%</div>
        </div>
        <div>
          <div className="text-xs opacity-80">i-Ready Math Level 3+</div>
          <div className="text-3xl font-bold">{o.pct_iready_level_3_plus}%</div>
        </div>
        <div className="border-l border-white/20">
          <div className="text-xs opacity-80">🎯 GOAL: Level 3+ in BOTH</div>
          <div className="text-3xl font-bold">{o.pct_goal_both}%</div>
        </div>
      </div>

      {/* Overall */}
      <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-5 grid md:grid-cols-4 gap-4">
        <div>
          <div className="text-xs text-gray-500">% Level 3+ ({fast.period})</div>
          <div
            className={`text-4xl font-bold ${
              o.pct_level_3_plus >= 50 ? "text-green-600" : "text-red-600"
            }`}
          >
            {o.pct_level_3_plus}%
          </div>
          <div className="text-xs text-gray-400">Goal: all L3+ by PM3</div>
        </div>
        <div className="md:col-span-2">
          <div className="text-xs text-gray-500 mb-1">
            Achievement level distribution ({o.students_tested} tested)
          </div>
          <div className="flex items-end gap-2 h-20">
            {["1", "2", "3", "4", "5"].map((lv) => (
              <div key={lv} className="flex-1 text-center">
                <div className="h-14 flex items-end justify-center">
                  <div
                    className={`w-full rounded-t ${
                      Number(lv) >= 3 ? "bg-green-500" : "bg-red-400"
                    }`}
                    style={{ height: `${((dist[lv] || 0) / maxD) * 100}%` }}
                  />
                </div>
                <div className="text-xs font-semibold">{dist[lv] || 0}</div>
                <div className="text-[10px] text-gray-400">L{lv}</div>
              </div>
            ))}
          </div>
        </div>
        <div>
          <div className="text-xs text-gray-500">Overall % correct</div>
          <div className="text-2xl font-bold text-gray-800">
            {o.overall_pct_correct}%
          </div>
          <div className="text-xs text-gray-500 mt-1">
            {o.standards_assessed} standards assessed · avg scale {o.avg_scale_score}
          </div>
        </div>
      </div>

      {/* Scale-score targets — where students need to be */}
      {fast.scale_targets && fast.scale_targets.length > 0 && (
        <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-4">
          <div className="text-sm font-semibold text-gray-700 mb-2">
            📐 Scale-score targets (Grade {fast.grade}) — where each student needs to be
          </div>
          <div className="flex flex-wrap gap-2">
            {fast.scale_targets.map((t: any) => (
              <div
                key={t.level}
                className={`rounded-lg px-3 py-2 text-sm border ${
                  t.level >= 3
                    ? "bg-green-50 border-green-200 text-green-800"
                    : "bg-amber-50 border-amber-200 text-amber-800"
                }`}
              >
                <b>Level {t.level}</b> starts at a scale score of{" "}
                <b>{t.scale_at_or_above}</b>
                {t.level === 3 && " (on grade — the school goal)"}
              </div>
            ))}
          </div>
          <div className="text-xs text-gray-400 mt-2">
            A student&apos;s &quot;points to the next level&quot; = the next level&apos;s
            cut score minus their current scale score (shown in the target lists below).
          </div>
        </div>
      )}

      <div className="grid md:grid-cols-2 gap-4">
        {/* By domain */}
        <Card title="Performance by Domain">
          <div className="space-y-2">
            {fast.by_domain.map((d: any) => (
              <div key={d.domain}>
                <div className="flex justify-between text-xs mb-0.5">
                  <span className="text-gray-700">{d.domain}</span>
                  <span className="font-semibold">{d.pct}%</span>
                </div>
                <div className="h-2 bg-gray-100 rounded">
                  <div
                    className={`h-2 rounded ${
                      d.pct >= 60 ? "bg-green-500" : d.pct >= 40 ? "bg-yellow-500" : "bg-red-500"
                    }`}
                    style={{ width: `${d.pct}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </Card>

        {/* Focus standards */}
        <Card title="Focus Standards (lowest benchmarks)">
          <div className="space-y-1.5">
            {fast.focus_standards.map((b: any) => (
              <div key={b.benchmark} className="flex items-start gap-2 text-sm">
                <span className="text-red-600 font-bold w-10">{b.pct}%</span>
                <div>
                  <span className="font-medium">{b.benchmark}</span>
                  {b.description && (
                    <span className="text-gray-500 text-xs"> — {b.description}</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {/* Most heavily tested standards (by item weight) */}
      {fast.most_tested && fast.most_tested.length > 0 && (
        <Card title="Most heavily tested standards (by number of points on the test)">
          <div className="grid sm:grid-cols-2 gap-x-6 gap-y-1.5">
            {fast.most_tested.map((b: any) => (
              <div key={b.benchmark} className="flex items-start gap-2 text-sm">
                <span className="font-semibold text-gray-700 w-12 whitespace-nowrap">
                  {b.n} pts
                </span>
                <div>
                  <span className="font-medium">{b.benchmark}</span>
                  <span
                    className={`ml-1 text-xs font-semibold ${
                      b.pct >= 60 ? "text-green-700" : b.pct >= 40 ? "text-amber-700" : "text-red-600"
                    }`}
                  >
                    {b.pct}%
                  </span>
                  {b.description && (
                    <span className="text-gray-500 text-xs"> — {b.description}</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* Standards by achievement level — path to the next level */}
      {fast.by_level && Object.keys(fast.by_level).length > 0 && (
        <Card title="Path to Level 3+ — Standards to master by achievement level">
          <div className="grid md:grid-cols-2 lg:grid-cols-3 gap-3">
            {Object.entries(fast.by_level).map(([lv, info]: any) => (
              <div key={lv} className="border border-gray-100 rounded-lg p-3">
                <div className="font-semibold text-sm text-gray-800">
                  Level {lv}{" "}
                  <span className="text-xs text-gray-400">
                    ({info.n_students} students)
                  </span>
                </div>
                {info.next_level && (
                  <div className="text-xs text-avocado-dark mb-1">
                    To reach Level {info.next_level}, focus on:
                  </div>
                )}
                <ul className="space-y-1">
                  {info.focus_to_advance.slice(0, 5).map((b: any) => (
                    <li key={b.benchmark} className="text-xs">
                      <span className="font-medium">{b.benchmark}</span>
                      <span className="text-red-600"> {b.pct}%</span>
                      {b.description && (
                        <span className="text-gray-500"> — {b.description}</span>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* Target students */}
      <div className="grid md:grid-cols-2 gap-4">
        <Card title="🎯 Bubble — Level 2 closest to Level 3">
          <TargetList rows={fast.target_students.bubble_level2} showScale />
        </Card>
        <Card title="Lowest — Level 1 needing intensive support">
          <TargetList rows={fast.target_students.lowest_level1} />
        </Card>
      </div>
    </div>
  );
}

function TargetList({ rows, showScale }: { rows: any[]; showScale?: boolean }) {
  if (!rows || rows.length === 0)
    return <p className="text-sm text-gray-400">None.</p>;
  return (
    <table className="w-full text-sm">
      <tbody>
        {rows.map((s: any) => (
          <tr key={s.student_id} className="border-b border-gray-50 last:border-0 hover:bg-avocado/5 transition-colors">
            <td className="py-1">{s.name}</td>
            <td className="py-1 text-right text-gray-500">{s.percent_score}%</td>
            {showScale && (
              <td className="py-1 text-right text-gray-400 text-xs">
                {s.scale_score}
              </td>
            )}
            {s.points_to_next != null && s.next_level != null && (
              <td className="py-1 text-right text-xs font-semibold text-avocado-dark whitespace-nowrap">
                {s.points_to_next > 0
                  ? `+${s.points_to_next} → L${s.next_level}`
                  : `at L${s.next_level}+`}
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ProficiencyCard({ title, data }: { title: string; data: any }) {
  const periods = ["Baseline", ...PM].filter((p) => data && data[p]);
  return (
    <Card title={title}>
      {periods.length === 0 ? (
        <p className="text-sm text-gray-400">No FAST data yet.</p>
      ) : (
        <div className="flex items-end gap-4">
          {periods.map((p) => {
            const d = data[p];
            const color =
              d.pct_proficient >= 60
                ? "bg-green-500"
                : d.pct_proficient >= 40
                ? "bg-yellow-500"
                : "bg-red-500";
            return (
              <div key={p} className="flex-1 text-center">
                <div className="h-28 flex items-end justify-center">
                  <div
                    className={`${color} w-10 rounded-t`}
                    style={{ height: `${Math.max(4, d.pct_proficient)}%` }}
                    title={`${d.proficient}/${d.n}`}
                  />
                </div>
                <div className="text-lg font-bold text-gray-800">
                  {d.pct_proficient}%
                </div>
                <div className="text-xs text-gray-500">{p}</div>
                <div className="text-[10px] text-gray-400">n={d.n}</div>
              </div>
            );
          })}
        </div>
      )}
    </Card>
  );
}

function Card({
  title,
  children,
  className,
  action,
}: {
  title: string;
  children: React.ReactNode;
  className?: string;
  action?: React.ReactNode;
}) {
  return (
    <div
      className={`bg-white rounded-2xl border border-gray-100 shadow-sm p-5 ${
        className || ""
      }`}
    >
      <div className="flex items-start justify-between gap-3 mb-3">
        <h2 className="text-sm font-semibold text-gray-700">{title}</h2>
        {action}
      </div>
      {children}
    </div>
  );
}
