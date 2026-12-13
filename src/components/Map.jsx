import { useState, useEffect, useLayoutEffect } from "react";
import { createPortal } from "react-dom";
import { useMap } from "../hooks/useMap";
import { useHeatmap } from "../hooks/useHeatmap";
import { useNetworkEditor } from "../hooks/useNetworkEditor";
import { useStreetView } from "../hooks/useStreetView";
import { NetworkEditorMenu } from "./NetworkEditorMenu";
import { StreetViewPanel } from "./StreetViewPanel";
import { tileToLngLatBounds } from "../utils/tileUtils";

const MICRO_ZOOM = 18.5;

function formatValue(v) {
  if (v === undefined || v === null) return "—";
  if (Math.abs(v) >= 1000) return v.toLocaleString(undefined, { maximumFractionDigits: 0 });
  if (Number.isInteger(v)) return String(v);
  return v.toFixed(2);
}

function TileSelectorOverlay({ mapRef, selectedTiles, previewTiles, brushActive }) {
  const [positions, setPositions] = useState([]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const allTiles = brushActive
      ? new Set([...selectedTiles, ...previewTiles])
      : selectedTiles;

    const reproject = () => {
      const pts = [];
      for (const tid of allTiles) {
        const [x, y] = tid.split("_").map(Number);
        const [w, , , n] = tileToLngLatBounds(x, y, 18);
        const px = map.project([w, n]);
        pts.push({
          tid,
          px: px.x,
          py: px.y,
          isPreview: previewTiles.has(tid) && !selectedTiles.has(tid),
        });
      }
      setPositions(pts);
    };

    reproject();
    if (allTiles.size === 0) return;
    map.on("move", reproject);
    map.on("zoom", reproject);
    return () => {
      map.off("move", reproject);
      map.off("zoom", reproject);
    };
  }, [mapRef, selectedTiles, previewTiles, brushActive]);

  if (positions.length === 0) return null;

  return (
    <>
      {positions.map(({ tid, px, py, isPreview }) => (
        <div
          key={tid}
          style={{
            position:       "absolute",
            left:           px + 5,
            top:            py + 5,
            width:          16,
            height:         16,
            borderRadius:   4,
            background:     isPreview ? "rgba(74,144,217,0.25)" : "#4a90d9",
            border:         isPreview ? "1.5px solid #4a90d9" : "1.5px solid #fff",
            boxShadow:      "0 1px 4px rgba(0,0,0,0.2)",
            display:        "flex",
            alignItems:     "center",
            justifyContent: "center",
            pointerEvents:  "none",
            zIndex:         10,
            transition:     "background 0.1s",
          }}
        >
          {!isPreview && (
            <svg viewBox="0 0 12 12" width="10" height="10">
              <path
                d="M2.5 6l2.5 2.5 4.5-5"
                fill="none" stroke="#fff"
                strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"
              />
            </svg>
          )}
        </div>
      ))}
    </>
  );
}


// The map and its left pane. children(mapProps) renders the mode's map layers and
// right pane; a mode puts its map overlays into mapProps.pane with createPortal.
export function MapView({ center, zoom, children }) {
  const { mapContainerRef, mapRef, mapReady, bounds, mapZoom, flyToTile, fitToTile } = useMap(center, zoom);
  const [pane, setPane] = useState(null);

  return (
    <>
      <div ref={setPane} className="leftPane" style={{ position: "relative" }}>
        <div ref={mapContainerRef} className="map" />
      </div>

      {mapReady && pane && children({ bounds, mapZoom, flyToTile, fitToTile, mapRef, pane })}
    </>
  );
}

// The polygons and network mode's own map layers (heat map, network editor, Street
// View) and their overlays. Lines mode unmounts it, which removes those layers.
// children({ dirty, saving, handleSave }) renders the rest of the mode one render
// later, so its layers stack above these, as in v1.0.0, also when the mode is
// mounted again after lines mode.
export function ModelMapLayers({
  mapRef,
  pane,
  mapZoom,
  networkData,
  reloadNetwork,
  meta2x2,
  sortKey,
  filterIds   = null,
  brushActive = false,
  selectedTiles,
  previewTiles,
  isDrawing   = false,
  onToggleDraw,
  children,
}) {
  const [heatmapOn, setHeatmapOn] = useState(true);

  const valueRange = useHeatmap(mapRef, meta2x2, sortKey, heatmapOn && mapZoom < 16, filterIds);

  const { contextMenu, setContextMenu, splitEdge, deleteNode, saveNetwork, dirty, saving } =
    useNetworkEditor(mapRef, networkData);

  const { panel: svPanel, closePanel: closeSV, onPanoChange } =
    useStreetView(mapRef, mapZoom, brushActive);

  const handleSave = async () => {
    if (await saveNetwork()) reloadNetwork();
  };

  const isMicro = mapZoom >= MICRO_ZOOM;

  const [ready, setReady] = useState(false);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- runs once, after this component's map effects
  useEffect(() => setReady(true), []);
  // MapLibre ignores its ResizeObserver's first report: resize once the right pane is there (issue #19).
  useLayoutEffect(() => {
    if (ready) mapRef.current?.resize();
  }, [ready, mapRef]);

  return (
    <>
      {createPortal(
        <>
          <TileSelectorOverlay
            mapRef={mapRef}
            selectedTiles={selectedTiles ?? new Set()}
            previewTiles={previewTiles   ?? new Set()}
            brushActive={brushActive}
          />

          <NetworkEditorMenu
            contextMenu={contextMenu}
            setContextMenu={setContextMenu}
            splitEdge={splitEdge}
            deleteNode={deleteNode}
          />

          {mapZoom < 16 && (
            <div className="mapOverlayControl">
              <label className="toggleLabel">
                <span className="toggleText">Heatmap</span>
                <span
                  className={`toggleTrack ${heatmapOn ? "on" : ""}`}
                  onClick={() => setHeatmapOn((v) => !v)}
                >
                  <span className="toggleThumb" />
                </span>
              </label>
            </div>
          )}

          {heatmapOn && mapZoom < 16 && (
            <div className="mapLegend">
              <div className="legendTitle">{sortKey}</div>
              <div className="legendBar" />
              <div className="legendLabels">
                <span>{formatValue(valueRange.min)}</span>
                <span>{formatValue(valueRange.max)}</span>
              </div>
            </div>
          )}

          {isMicro && (
            <button
              className={`drawPolygonBtn${isDrawing ? " active" : ""}`}
              onClick={onToggleDraw}
              title={isDrawing ? "Cancel drawing (Esc)" : "Draw polygon"}
            >
              <svg width="15" height="15" viewBox="0 0 16 16" fill="none"
                stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round">
                <polygon points="8,1 14,5 14,11 8,15 2,11 2,5" />
                <circle cx="8"  cy="1"  r="1.5" fill="currentColor" stroke="none" />
                <circle cx="14" cy="5"  r="1.5" fill="currentColor" stroke="none" />
                <circle cx="14" cy="11" r="1.5" fill="currentColor" stroke="none" />
                <circle cx="8"  cy="15" r="1.5" fill="currentColor" stroke="none" />
                <circle cx="2"  cy="11" r="1.5" fill="currentColor" stroke="none" />
                <circle cx="2"  cy="5"  r="1.5" fill="currentColor" stroke="none" />
              </svg>
            </button>
          )}

          <StreetViewPanel panel={svPanel} onClose={closeSV} onPanoChange={onPanoChange} />
        </>,
        pane,
      )}

      {ready && children({ dirty, saving, handleSave })}
    </>
  );
}
