// The editor's modes, over the map: polygons and network (v1.0.0), or lines.
// onChange is called with the other mode; the caller checks for unsaved work.
const MODES = { model: "Polygons and network", lines: "Lines" };

export function ModeSwitch({ mode, onChange }) {
  return (
    <div className="modeSwitch" role="group" aria-label="Mode">
      {Object.entries(MODES).map(([key, label]) => (
        <button
          key={key}
          className={key === mode ? "on" : ""}
          aria-pressed={key === mode}
          onClick={() => key !== mode && onChange(key)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
