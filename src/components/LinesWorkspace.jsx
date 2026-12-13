import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ModeSwitch } from "./ModeSwitch";
import { useLinesMap } from "../hooks/useLinesMap";
import { linesApi, reasons } from "../utils/linesApi";
import {
  KINDS, SEEN, MARK_COLOR, fromVersion, toBody, newHistory, commit, undo, redo,
  deleteVertex, splitLine, deleteFeature, updateFeature, points,
  startInterval, tickInterval, closeInterval, foreignLayers,
} from "../utils/linesModel";

const IDLE_MIN = 5;   // the timer pauses itself after this long without a mouse or key event, as in trace.html
const LABELLER_KEY = "stewards-labeller";
const TOOL_KEYS = [...Object.keys(KINDS), "mark"];

const now = () => new Date().toISOString();
const hms = (ms) => {
  const s = Math.round(ms / 1000);
  return `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};
const timed = (timing) => timing.reduce((sum, t) => sum + Date.parse(t.end) - Date.parse(t.start), 0);

function bboxOutline([w, s, e, n]) {
  return { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] } };
}

function download(name, data) {
  const link = Object.assign(document.createElement("a"), {
    href: URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/geo+json" })),
    download: name,
  });
  link.click();
  URL.revokeObjectURL(link.href);
}

// Lines mode (docs/lines.md): the task list, one open task, its drawing, timer,
// saves, submit and history. The map shows only the photos and lines mode's own
// layers: the polygons and network mode is unmounted, with its layers.
export function LinesWorkspace({ mapRef, pane, onLeave }) {
  const [labeller, setLabeller] = useState(() => localStorage.getItem(LABELLER_KEY) ?? "");
  const [list, setList] = useState(null);           // GET /api/lines/tasks
  const [task, setTask] = useState(null);           // the open task: { ...list entry, version, state, etag }
  const [hist, setHist] = useState(() => newHistory([]));
  const [timing, setTiming] = useState([]);
  const [saved, setSaved] = useState({ features: hist.present, timing: "[]" });
  const [recording, setRecording] = useState(false);
  const [versions, setVersions] = useState([]);
  const [tool, setTool] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [menu, setMenu] = useState(null);
  const [options, setOptions] = useState({ seen: "trees", unsure: false, note: "" });
  const [status, setStatus] = useState("");
  const [refusal, setRefusal] = useState([]);       // the server's reasons, as given
  const [busy, setBusy] = useState(false);
  const [photoDown, setPhotoDown] = useState(false);   // the County's server failed a photo tile
  const lastActive = useRef(0);

  const features = hist.present;
  const dirty = !!task && (features !== saved.features || JSON.stringify(timing) !== saved.timing);
  const submitted = task?.state === "submitted";
  const canEdit = !!task && !submitted && recording && !!labeller;

  const say = useCallback((text, why = []) => { setStatus(text); setRefusal(why); }, []);

  const loadList = useCallback(async () => {
    const r = await linesApi.tasks();
    if (r.ok) setList(r.data);
    else say("Could not load the tasks.", reasons(r));
  }, [say]);
  // The list comes from the API (an external system); setState runs after the fetch.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => { loadList(); }, [loadList]);

  const loadHistory = useCallback(async (id) => {
    const r = await linesApi.history(id);
    setVersions(r.ok ? r.data : []);
  }, []);

  // The timer: drawing and editing only while it runs; intervals { task, start, end }.
  const pause = useCallback((at = now()) => {
    if (!recording) return;
    setRecording(false);
    setTool(null);
    setTiming((t) => closeInterval(t, at));
  }, [recording]);
  const start = () => {
    if (!labeller) return say("Type your initials first.");
    if (!task || submitted) return;
    lastActive.current = Date.now();
    setTiming((t) => startInterval(t, task.id, now()));
    setRecording(true);
  };
  useEffect(() => {
    if (!recording) return;
    const id = setInterval(() => {
      if (Date.now() - lastActive.current > IDLE_MIN * 60000) {
        pause(new Date(lastActive.current).toISOString());
        say(`Paused after ${IDLE_MIN} minutes without activity; that time is not counted.`);
      } else setTiming((t) => tickInterval(t, now()));
    }, 1000);
    const active = () => { lastActive.current = Date.now(); };
    const names = ["mousemove", "mousedown", "wheel", "keydown"];
    names.forEach((n) => document.addEventListener(n, active, { passive: true }));
    return () => {
      clearInterval(id);
      names.forEach((n) => document.removeEventListener(n, active));
    };
  }, [recording, pause, say]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const leaveOk = () =>
    !dirty || confirm(`Task ${task.id} has unsaved work (edits or timed minutes). Leave it without saving?`);

  const open = useCallback(async (entry, { fit = true } = {}) => {
    setBusy(true);
    const r = await linesApi.open(entry.id);
    setBusy(false);
    if (!r.ok) return say(`Could not open task ${entry.id}.`, reasons(r));
    const v = r.data;
    // A blind task opens only on a map without any model layer.
    const left = foreignLayers(mapRef.current.getStyle().layers);
    if (v.blind && left.length) {
      console.error("Model layers on the map while opening a blind task:", left);
      setTask(null);
      return say("This task cannot open while model layers are on the map. Reload the page.");
    }
    const fs = fromVersion(v);
    setTask({ ...entry, blind: v.blind, state: v.state ?? "in_progress", version: v.version, etag: r.etag });
    setHist(newHistory(fs));
    setTiming(v.timing ?? []);
    setSaved({ features: fs, timing: JSON.stringify(v.timing ?? []) });
    setRecording(false);
    setTool(null);
    setSelectedId(null);
    setMenu(null);
    say(v.state === "submitted" ? "Submitted. Restore a version from the history to change it." : "");
    loadHistory(entry.id);
    if (fit) {
      const [w, s, e, n] = entry.bbox;
      mapRef.current.fitBounds([[w, s], [e, n]], { padding: 40, duration: 600 });
    }
  }, [mapRef, say, loadHistory]);

  const choose = (entry) => {
    if (task?.id === entry.id) return;
    if (!leaveOk()) return;
    pause();
    open(entry);
  };

  const offerReload = () => {
    if (confirm("This task was changed elsewhere since you opened it, so it was not saved.\n\nReload it now? Your unsaved edits will be lost.")) {
      open(task, { fit: false });
    }
  };

  // PUTs the features with the given intervals; returns the new ETag, or null when refused.
  const put = async (sent) => {
    if (!labeller) { say("Type your initials first."); return null; }
    setBusy(true);
    const r = await linesApi.save(task.id, task.etag, toBody(features, labeller, sent));
    setBusy(false);
    if (r.status === 412) { offerReload(); return null; }
    if (!r.ok) { say(`Not saved (${r.status}).`, reasons(r)); return null; }
    setTask((t) => ({ ...t, version: r.data.version, etag: r.etag, state: "in_progress" }));
    setSaved({ features, timing: JSON.stringify(sent) });
    say(`Saved as version ${r.data.version}.`);
    loadHistory(task.id);
    loadList();
    return r.etag;
  };
  // While the timer runs, the open interval is saved up to now and keeps running.
  const save = () => put(recording ? tickInterval(timing, now()) : timing);

  // Submit takes no body: the server checks the current version, so save it first
  // (with the timer stopped) and submit with the ETag that save returned.
  const submit = async () => {
    const sent = recording ? closeInterval(timing, now()) : timing;
    setRecording(false);
    setTool(null);
    setTiming(sent);
    const etag = await put(sent);
    if (!etag) return;
    setBusy(true);
    const r = await linesApi.submit(task.id, etag);
    setBusy(false);
    if (r.status === 412) return offerReload();
    if (!r.ok) return say("Not submitted:", reasons(r));
    await open(task, { fit: false });
    say(`Submitted as version ${r.data.version}.`);
    loadList();
  };

  const restore = async (version) => {
    if (!leaveOk()) return;
    pause();
    setBusy(true);
    const r = await linesApi.restore(task.id, version, task.etag);
    setBusy(false);
    if (r.status === 412) return offerReload();
    if (!r.ok) return say(`Version ${version} was not restored.`, reasons(r));
    await open(task, { fit: false });
    say(`Version ${version} restored as version ${r.data?.version ?? "new"}.`);
    loadList();
  };

  const exportAll = async () => {
    const r = await linesApi.export();
    if (!r.ok) return say("Could not export.", reasons(r));
    download(`lines_export_${now().slice(0, 10)}.geojson`, r.data);
    say(`Exported ${r.data.features?.length ?? 0} features from ${r.data.metadata?.done?.length ?? 0} submitted tasks.`);
  };

  const leave = () => {
    if (!leaveOk()) return;
    pause();
    onLeave();
  };

  // Every edit goes through here, so it lands on the undo stack.
  const edit = useCallback((fn, added = false) => {
    try {
      setHist((h) => commit(h, fn(h.present)));
      if (added) setOptions((o) => ({ ...o, note: "" }));   // the note was for that piece, as in trace.html
      setMenu(null);
      setRefusal([]);
    } catch (err) { say(err.message); }
  }, [say]);

  const pickTool = useCallback((next) => {
    setMenu(null);
    if (next && !canEdit) {
      return say(!task ? "Open a task first." : submitted ? "Submitted: restore a version to change it."
        : !labeller ? "Type your initials first." : "The timer is paused: press Start or Resume to draw or edit.");
    }
    setTool((t) => (t === next ? null : next));
    if (next !== "edit") setSelectedId(null);
  }, [canEdit, task, submitted, labeller, say]);

  const step = useCallback((fn) => {
    if (!canEdit) return say("The timer is paused: press Start or Resume to draw or edit.");
    setHist(fn);
    setSelectedId(null);
  }, [canEdit, say]);

  useEffect(() => {
    const onKey = (e) => {
      if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
      const key = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && key === "z") { e.preventDefault(); step(e.shiftKey ? redo : undo); return; }
      if ((e.ctrlKey || e.metaKey) && key === "y") { e.preventDefault(); step(redo); return; }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "Escape") { setTool(null); setMenu(null); return; }
      if (e.key === "Delete" && selectedId && canEdit) { edit((fs) => deleteFeature(fs, selectedId)); setSelectedId(null); return; }
      const next = TOOL_KEYS[Number(e.key) - 1] ?? { e: "edit", d: "delete" }[key];
      if (next) pickTool(next);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [step, pickTool, edit, selectedId, canEdit]);

  // The API gives each task's bbox; its outline polygon, when the API gives one, is used instead.
  const outline = useMemo(() => (!task ? null : task.outline
    ? { type: "Feature", properties: {}, geometry: task.outline } : bboxOutline(task.bbox)), [task]);

  useLinesMap(mapRef, {
    outline, features, selectedId, options,
    tool: canEdit ? tool : null,
    onEdit: edit,
    onSelect: setSelectedId,
    onMenu: setMenu,
    onError: (message) => say(message),
    onPhotoError: () => setPhotoDown(true),
  });

  const menuFeature = menu && features.find((f) => f.id === menu.id);
  const tasks = list?.tasks ?? [];

  return (
    <>
      {createPortal(
        <>
          <ModeSwitch mode="lines" onChange={leave} />
          {menuFeature && (
            <div className="editorMenu" style={{ left: menu.x, top: menu.y }} onMouseDown={(e) => e.stopPropagation()}>
              <div className="editorMenuTitle">Point</div>
              <button className="editorMenuItem danger" onClick={() => edit((fs) => deleteVertex(fs, menu.id, menu.i))}>
                Delete point
              </button>
              {menuFeature.geometry.type === "LineString" && menu.i > 0 && menu.i < points(menuFeature).length - 1 && (
                <button className="editorMenuItem" onClick={() => edit((fs) => splitLine(fs, menu.id, menu.i))}>
                  Split the line here
                </button>
              )}
              <button className="editorMenuItem cancel" onClick={() => setMenu(null)}>Cancel</button>
            </div>
          )}
        </>,
        pane,
      )}

      <div className="rightPane linesPane">
        <div className="header">
          <div>
            <div className="title">Lines</div>
            <div className="sub">
              {list ? `${tasks.length} tasks · ${tasks.filter((t) => t.state === "submitted").length} submitted` : "Loading the tasks..."}
            </div>
            {photoDown && <div className="sub linesPaused">The County's photo server did not answer: parts of the photo may be missing.</div>}
          </div>
          <div className="linesRow">
            <label>
              Initials{" "}
              <input
                value={labeller}
                size={6}
                maxLength={16}
                onChange={(e) => {
                  const v = e.target.value.replace(/[^A-Za-z0-9]/g, "");
                  pause();
                  setLabeller(v);
                  localStorage.setItem(LABELLER_KEY, v);
                }}
              />
            </label>
            <button onClick={exportAll}>Export</button>
          </div>
        </div>

        <div className="linesBody">
          {task && (
            <section className="linesTask">
              <div className="linesTaskTitle">
                {task.street || task.id} <span className="sub">{task.type} · {task.id} · version {task.version} · {task.state.replace("_", " ")}</span>
              </div>
              {task.blind && <div className="linesBlind">Draw from the photo.</div>}

              <div className="linesRow">
                <button className={recording ? "on" : ""} disabled={submitted} onClick={() => (recording ? pause() : start())}>
                  {recording ? "Pause" : timing.length ? "Resume" : "Start"}
                </button>
                <span className={recording ? "" : "linesPaused"}>
                  {recording ? "" : "Paused, drawing blocked · "}this task {hms(timed(timing))}
                </span>
              </div>

              <div className="linesRow">
                {Object.entries(KINDS).map(([kind, { label, color }], i) => (
                  <button key={kind} className={tool === kind ? "on" : ""} title={`key ${i + 1}`} onClick={() => pickTool(kind)}>
                    <span className="linesSwatch" style={{ background: color }} />{label}
                  </button>
                ))}
              </div>
              <div className="linesRow">
                <button className={tool === "mark" ? "on" : ""} title="key 5" onClick={() => pickTool("mark")}>Mark a stretch</button>
                <select value={options.seen} onChange={(e) => setOptions((o) => ({ ...o, seen: e.target.value }))}>
                  {Object.entries(SEEN).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
                <label>
                  <input type="checkbox" checked={options.unsure}
                    onChange={(e) => setOptions((o) => ({ ...o, unsure: e.target.checked }))} /> unsure
                </label>
              </div>
              <div className="linesRow">
                <button className={tool === "edit" ? "on" : ""} title="key E" onClick={() => pickTool("edit")}>Edit</button>
                <button className={tool === "delete" ? "on" : ""} title="key D" onClick={() => pickTool("delete")}>Delete</button>
                <button disabled={!hist.past.length} title="Ctrl+Z" onClick={() => step(undo)}>Undo</button>
                <button disabled={!hist.future.length} title="Ctrl+Shift+Z" onClick={() => step(redo)}>Redo</button>
              </div>
              <input
                className="linesNote"
                placeholder="note for the next piece or mark (optional)"
                value={options.note}
                onChange={(e) => setOptions((o) => ({ ...o, note: e.target.value }))}
              />
              <div className="linesHint">
                {KINDS[tool] ? (KINDS[tool].shape === "Polygon"
                  ? "Click the corners, then the first corner (or double-click, or Enter) to close it. Backspace removes the last point, Esc stops."
                  : "Click to add points; double-click or Enter to finish. Backspace removes the last point, Esc stops.")
                  : tool === "mark" ? "Drag a box over the stretch. Esc stops."
                  : tool === "edit" ? "Click a piece; drag a point to move it, click a middle point to add one, right-click a point to delete it or split the line there. Delete removes the piece."
                  : tool === "delete" ? "Click a piece to delete it. Esc stops." : ""}
              </div>

              <div className="linesRow">
                <button disabled={busy || submitted || !dirty} onClick={save}>{dirty ? "Save" : "Saved"}</button>
                <button disabled={busy || submitted} onClick={submit}>Submit</button>
              </div>
              {(status || refusal.length > 0) && (
                <div className={refusal.length ? "linesStatus refused" : "linesStatus"}>
                  {status}
                  {refusal.length > 0 && <ul>{refusal.map((r, i) => <li key={i}>{r}</li>)}</ul>}
                </div>
              )}

              <details open>
                <summary>Pieces ({features.length})</summary>
                <ul className="linesList">
                  {features.map((f) => (
                    <li key={f.id} className={f.id === selectedId ? "now" : ""} onClick={() => tool === "edit" && setSelectedId(f.id)}>
                      <span className="linesSwatch" style={{ background: f.kind === "mark" ? MARK_COLOR[f.seen] : KINDS[f.kind]?.color }} />
                      <span className="grow">
                        {f.kind === "mark" ? `Mark: ${SEEN[f.seen]?.toLowerCase()}${f.unsure ? ", unsure" : ""}` : KINDS[f.kind]?.label}
                        {f.note ? ` · ${f.note}` : ""}
                      </span>
                      <button title="Edit note" disabled={!canEdit} onClick={(e) => {
                        e.stopPropagation();
                        const note = prompt("Note", f.note);
                        if (note !== null) edit((fs) => updateFeature(fs, f.id, { note }));
                      }}>✎</button>
                      <button title="Delete" disabled={!canEdit} onClick={(e) => {
                        e.stopPropagation();
                        edit((fs) => deleteFeature(fs, f.id));
                      }}>×</button>
                    </li>
                  ))}
                </ul>
              </details>

              <details>
                <summary>History ({versions.length + 1})</summary>
                <ul className="linesList">
                  {[{ version: 0, action: "the starting lines", state: "new" }, ...versions].reverse().map((v) => (
                    <li key={v.version}>
                      <span className="grow">
                        {v.version ? `v${v.version} · ${v.action} · ${v.state.replace("_", " ")} · ${v.labeller} · ${new Date(v.saved).toLocaleString()}`
                          : `v0 · ${v.action}`}
                      </span>
                      {!(v.version === task.version && !submitted) && (
                        <button disabled={busy} onClick={() => restore(v.version)}>Restore</button>
                      )}
                    </li>
                  ))}
                </ul>
              </details>
            </section>
          )}

          {!task && status && <div className="linesStatus refused">{status}{refusal.length > 0 && <ul>{refusal.map((r, i) => <li key={i}>{r}</li>)}</ul>}</div>}

          <table className="linesTasks">
            <thead><tr><th>Task</th><th>Street</th><th>Type</th><th>State</th><th>Version</th></tr></thead>
            <tbody>
              {tasks.map((t) => (
                <tr key={t.id} className={t.id === task?.id ? "now" : ""} onClick={() => choose(t)}>
                  <td>{t.id}</td><td>{t.street}</td><td>{t.type}</td><td>{t.state.replace("_", " ")}</td><td>{t.version ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
