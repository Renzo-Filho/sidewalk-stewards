import { useEffect, useRef, useState, useCallback } from "react";
import { parseNetwork, edgeCoords, splitEdge as splitNetEdge, joinNodes, deleteNode as deleteNetNode, exportToGeoJSON } from "../utils/networkModel";
import { postNetwork } from "./useNetworkData";
import { whenMapLoaded } from "../utils/mapLoad";

const EDGE_SOURCE = "editor-edges-source";
const EDGE_LAYER  = "editor-edges-layer";
const EDGE_HIT    = "editor-edges-hit";
const NODE_SOURCE = "editor-nodes-source";
const NODE_LAYER  = "editor-nodes-layer";
const MESO_ZOOM   = 16;
const MICRO_ZOOM = 18.5;

function buildCaches({ nodes, edges }) {
  const nodeFeatMap = new Map();
  const edgeFeatMap = new Map();

  const nodeFC = {
    type: "FeatureCollection",
    features: [...nodes.values()].map((n) => {
      const f = {
        type: "Feature",
        properties: { id: n.id },
        geometry: { type: "Point", coordinates: [n.lng, n.lat] },
      };
      nodeFeatMap.set(n.id, f);
      return f;
    }),
  };

  const edgeFC = {
    type: "FeatureCollection",
    features: [...edges.values()].flatMap((e) => {
      const coords = edgeCoords(nodes, e);
      if (coords.length < 2) return [];
      const f = {
        type: "Feature",
        properties: { id: e.id },
        geometry: { type: "LineString", coordinates: coords },
      };
      edgeFeatMap.set(e.id, f);
      return f;
    }),
  };

  return { nodeFC, edgeFC, nodeFeatMap, edgeFeatMap };
}


export function useNetworkEditor(mapRef, networkData) {
  const addedRef       = useRef(false);
  const netRef         = useRef({ nodes: new Map(), edges: new Map(), nodeEdgeIndex: new Map() });
  const cacheRef       = useRef({ nodeFC: null, edgeFC: null, nodeFeatMap: new Map(), edgeFeatMap: new Map() });
  const draggingRef    = useRef(null);
  const hoveredNodeRef = useRef(null);

  const [contextMenu, setContextMenu] = useState(null);
  const [dirty, setDirty]             = useState(false);
  const [saving, setSaving]           = useState(false);

  const rebuild = (map, geojson) => {
    const net = parseNetwork(geojson);
    const cache = buildCaches(net);
    netRef.current = net;
    cacheRef.current = cache;
    setDirty(false);
    if (map && addedRef.current) {
      map.getSource(EDGE_SOURCE)?.setData(cache.edgeFC);
      map.getSource(NODE_SOURCE)?.setData(cache.nodeFC);
    }
  };

  useEffect(() => {
    if (!networkData) return;
    rebuild(mapRef.current, networkData);
  }, [networkData, mapRef]);

  const markDirty = () => setDirty(true);

  // Returns true when the caller should reload the network from the server.
  const saveNetwork = useCallback(async () => {
    const geojson = exportToGeoJSON(netRef.current);
    setSaving(true);
    try {
      const res = await postNetwork(geojson);
      if (res.status === 412) {
        return confirm(
          "The network was changed elsewhere since it was loaded, so it was not saved.\n\n" +
          "Reload it now? Your unsaved edits will be lost."
        );
      }
      if (!res.ok) {
        const text = await res.text();
        throw new Error(`Save failed (${res.status}): ${text}`);
      }
      setDirty(false);
      console.log("Network saved successfully");
      return true;
    } catch (err) {
      console.error("Failed to save network:", err);
      alert(`Failed to save network: ${err.message}`);
      return false;
    } finally {
      setSaving(false);
    }
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    const onMouseMove = (e) => {
      if (!draggingRef.current) return;
      const { nodeId } = draggingRef.current;
      const { lng, lat } = e.lngLat;
      const { nodes, edges, nodeEdgeIndex } = netRef.current;
      const { nodeFeatMap, edgeFeatMap, nodeFC, edgeFC } = cacheRef.current;

      const node = nodes.get(nodeId);
      if (!node) return;
      node.lng = lng;
      node.lat = lat;

      const nodeFeat = nodeFeatMap.get(nodeId);
      if (nodeFeat) nodeFeat.geometry.coordinates = [lng, lat];

      const connectedEdgeIds = nodeEdgeIndex.get(nodeId) ?? new Set();
      for (const eid of connectedEdgeIds) {
        const edge = edges.get(eid);
        const feat = edgeFeatMap.get(eid);
        if (!edge || !feat) continue;
        feat.geometry.coordinates = edge.nodeIds
          .map((id) => nodes.get(id))
          .filter(Boolean)
          .map((n) => [n.lng, n.lat]);
      }

      map.getSource(NODE_SOURCE)?.setData(nodeFC);
      map.getSource(EDGE_SOURCE)?.setData(edgeFC);
    };

    const onNodeMouseDown = (e) => {
      if (e.originalEvent?.button !== 0) return;
      e.preventDefault();
      const nodeId = e.features?.[0]?.properties?.id;
      if (!nodeId) return;
      const n = netRef.current.nodes.get(nodeId);
      if (!n) return;
      draggingRef.current = { nodeId, origLng: n.lng, origLat: n.lat };
      map.dragPan.disable();
      map.getCanvas().style.cursor = "grabbing";
      map.setFeatureState({ source: NODE_SOURCE, id: nodeId }, { dragging: true, hover: false });
    };

    const onMouseUp = (e) => {
      if (!draggingRef.current) return;
      map.dragPan.enable();
      map.getCanvas().style.cursor = "";
      map.setFeatureState({ source: NODE_SOURCE, id: draggingRef.current.nodeId }, { dragging: false });

      const hits = map.queryRenderedFeatures(e.point, { layers: [NODE_LAYER] });
      const target = hits.find((f) => f.properties.id !== draggingRef.current.nodeId);

      if (target) {
        const { nodeId: fromId, origLng, origLat } = draggingRef.current;
        const node = netRef.current.nodes.get(fromId);
        if (node) {
          node.lng = origLng;
          node.lat = origLat;
          const feat = cacheRef.current.nodeFeatMap.get(fromId);
          if (feat) feat.geometry.coordinates = [origLng, origLat];
          const { edges, nodeEdgeIndex } = netRef.current;
          for (const eid of nodeEdgeIndex.get(fromId) ?? []) {
            const edge = edges.get(eid);
            const edgeFeat = cacheRef.current.edgeFeatMap.get(eid);
            if (edge && edgeFeat) {
              edgeFeat.geometry.coordinates = edge.nodeIds
                .map((id) => netRef.current.nodes.get(id))
                .filter(Boolean)
                .map((n) => [n.lng, n.lat]);
            }
          }
        }

        const newEdge = joinNodes(netRef.current, fromId, target.properties.id);
        const coords = edgeCoords(netRef.current.nodes, newEdge);
        const newFeat = { type: "Feature", properties: { id: newEdge.id }, geometry: { type: "LineString", coordinates: coords } };
        cacheRef.current.edgeFeatMap.set(newEdge.id, newFeat);
        cacheRef.current.edgeFC.features.push(newFeat);
      }

      const { nodeId: dragId, origLng, origLat } = draggingRef.current;
      const draggedNode = netRef.current.nodes.get(dragId);
      if (draggedNode && (draggedNode.lng !== origLng || draggedNode.lat !== origLat)) {
        markDirty();
      }
      if (target) markDirty();

      map.getSource(NODE_SOURCE)?.setData(cacheRef.current.nodeFC);
      map.getSource(EDGE_SOURCE)?.setData(cacheRef.current.edgeFC);
      draggingRef.current = null;
    };

    const onEdgeContextMenu = (e) => {
      e.preventDefault();
      const edgeId = e.features?.[0]?.properties?.id;
      if (!edgeId) return;
      setContextMenu({ type: "edge", edgeId, x: e.point.x, y: e.point.y, lng: e.lngLat.lng, lat: e.lngLat.lat });
    };

    const onNodeContextMenu = (e) => {
      e.preventDefault();
      if (draggingRef.current) return;
      const nodeId = e.features?.[0]?.properties?.id;
      if (!nodeId) return;
      setContextMenu({ type: "node", nodeId, x: e.point.x, y: e.point.y });
    };

    const onMapClick = () => setContextMenu(null);

    const onNodeEnter = (e) => {
      if (draggingRef.current) return;
      const nodeId = e.features?.[0]?.properties?.id;
      if (!nodeId) return;
      hoveredNodeRef.current = nodeId;
      map.setFeatureState({ source: NODE_SOURCE, id: nodeId }, { hover: true });
      map.getCanvas().style.cursor = "grab";
    };
    const onNodeLeave = () => {
      if (draggingRef.current) return;
      if (hoveredNodeRef.current) {
        map.setFeatureState({ source: NODE_SOURCE, id: hoveredNodeRef.current }, { hover: false });
        hoveredNodeRef.current = null;
      }
      map.getCanvas().style.cursor = "";
    };
    const onEdgeEnter = () => { if (!draggingRef.current) map.getCanvas().style.cursor = "pointer"; };
    const onEdgeLeave = () => { if (!draggingRef.current) map.getCanvas().style.cursor = ""; };

    let cancelled = false;

    const init = () => {
      if (cancelled || addedRef.current) return;
      const { nodeFC, edgeFC } = cacheRef.current;

      map.addSource(EDGE_SOURCE, { type: "geojson", data: edgeFC ?? { type: "FeatureCollection", features: [] } });
      map.addLayer({
        id: EDGE_LAYER, type: "line", source: EDGE_SOURCE, minzoom: MESO_ZOOM,
        paint: {
          "line-color": "#e85d04",
          "line-width": ["interpolate", ["linear"], ["zoom"], 16, 3, 18, 4, 20, 5],
          "line-opacity": 1,
        },
      });
      map.addLayer({
        id: EDGE_HIT, type: "line", source: EDGE_SOURCE, minzoom: MICRO_ZOOM,
        paint: { "line-width": 14, "line-opacity": 0 },
      });

      map.addSource(NODE_SOURCE, { type: "geojson", promoteId: "id", data: nodeFC ?? { type: "FeatureCollection", features: [] } });
      map.addLayer({
        id: NODE_LAYER, type: "circle", source: NODE_SOURCE, minzoom: MICRO_ZOOM,
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 18, 4, 20, 7],
          "circle-color": [
            "case",
            ["boolean", ["feature-state", "dragging"], false], "#ff0000",
            ["boolean", ["feature-state", "hover"],    false], "#ffcc00",
            "#e85d04",
          ],
          "circle-stroke-width": 2,
          "circle-stroke-color": "#ffffff",
        },
      });

      addedRef.current = true;

      map.on("mousedown",   NODE_LAYER, onNodeMouseDown);
      map.on("mousemove",              onMouseMove);
      map.on("mouseup",                onMouseUp);
      map.on("contextmenu", EDGE_HIT,  onEdgeContextMenu);
      map.on("contextmenu", NODE_LAYER, onNodeContextMenu);
      map.on("click",                  onMapClick);
      map.on("mouseenter", NODE_LAYER, onNodeEnter);
      map.on("mouseleave", NODE_LAYER, onNodeLeave);
      map.on("mouseenter", EDGE_HIT,   onEdgeEnter);
      map.on("mouseleave", EDGE_HIT,   onEdgeLeave);
    };

    whenMapLoaded(map, init);

    return () => {
      cancelled = true;
      draggingRef.current = null;
      map.off("load", init);
      map.off("mousedown",   NODE_LAYER, onNodeMouseDown);
      map.off("mousemove",              onMouseMove);
      map.off("mouseup",                onMouseUp);
      map.off("contextmenu", EDGE_HIT,  onEdgeContextMenu);
      map.off("contextmenu", NODE_LAYER, onNodeContextMenu);
      map.off("click",                  onMapClick);
      map.off("mouseenter", NODE_LAYER, onNodeEnter);
      map.off("mouseleave", NODE_LAYER, onNodeLeave);
      map.off("mouseenter", EDGE_HIT,   onEdgeEnter);
      map.off("mouseleave", EDGE_HIT,   onEdgeLeave);
      try {
        [NODE_LAYER, EDGE_HIT, EDGE_LAYER].forEach((l) => { if (map.getLayer(l)) map.removeLayer(l); });
        [NODE_SOURCE, EDGE_SOURCE].forEach((s) => { if (map.getSource(s)) map.removeSource(s); });
      } catch { /* map may be gone */ }
      addedRef.current = false;
    };
  }, [mapRef]);

  const splitEdge = (edgeId, lng, lat) => {
    const { edgeFeatMap, edgeFC, nodeFeatMap, nodeFC } = cacheRef.current;
    const result = splitNetEdge(netRef.current, edgeId, lng, lat);
    if (!result) return;
    const { node, edges: halves } = result;

    const newNodeFeat = { type: "Feature", properties: { id: node.id }, geometry: { type: "Point", coordinates: [lng, lat] } };
    nodeFeatMap.set(node.id, newNodeFeat);
    nodeFC.features.push(newNodeFeat);

    const oldFeatIdx = edgeFC.features.findIndex((f) => f.properties.id === edgeId);
    if (oldFeatIdx !== -1) edgeFC.features.splice(oldFeatIdx, 1);
    edgeFeatMap.delete(edgeId);

    for (const e of halves) {
      const coords = edgeCoords(netRef.current.nodes, e);
      const f = { type: "Feature", properties: { id: e.id }, geometry: { type: "LineString", coordinates: coords } };
      edgeFeatMap.set(e.id, f);
      edgeFC.features.push(f);
    }

    const map = mapRef.current;
    if (map) {
      map.getSource(NODE_SOURCE)?.setData(nodeFC);
      map.getSource(EDGE_SOURCE)?.setData(edgeFC);
    }
    setContextMenu(null);
    markDirty();
  };

  const deleteNode = (nodeId) => {
    const { nodeFeatMap, nodeFC, edgeFeatMap, edgeFC } = cacheRef.current;

    for (const eid of deleteNetNode(netRef.current, nodeId)) {
      edgeFeatMap.delete(eid);
      const idx = edgeFC.features.findIndex((f) => f.properties.id === eid);
      if (idx !== -1) edgeFC.features.splice(idx, 1);
    }

    nodeFeatMap.delete(nodeId);
    const nIdx = nodeFC.features.findIndex((f) => f.properties.id === nodeId);
    if (nIdx !== -1) nodeFC.features.splice(nIdx, 1);

    const map = mapRef.current;
    if (map) {
      map.getSource(NODE_SOURCE)?.setData(nodeFC);
      map.getSource(EDGE_SOURCE)?.setData(edgeFC);
    }
    setContextMenu(null);
    markDirty();
  };

  return { contextMenu, setContextMenu, splitEdge, deleteNode, saveNetwork, dirty, saving };
}