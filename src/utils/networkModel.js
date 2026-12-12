// The editable pedestrian graph, as plain data:
//   nodes:         Map nodeId -> { id, lng, lat }
//   edges:         Map edgeId -> { id, nodeIds, properties }
//   nodeEdgeIndex: Map nodeId -> Set of edgeIds
// Every vertex of a line becomes a node; vertices closer than ~0.1 m
// (6 decimals) share a node. Each edge keeps its feature's properties.

function link(nodeEdgeIndex, nodeId, edgeId) {
  if (!nodeEdgeIndex.has(nodeId)) nodeEdgeIndex.set(nodeId, new Set());
  nodeEdgeIndex.get(nodeId).add(edgeId);
}

export function parseNetwork(geojson) {
  const byKey = new Map();
  const edges = new Map();
  const nodeEdgeIndex = new Map();
  let nc = 0, ec = 0;

  const getNode = (lng, lat) => {
    const key = `${lng.toFixed(6)},${lat.toFixed(6)}`;
    if (!byKey.has(key)) {
      const id = `n${nc++}`;
      byKey.set(key, { id, lng, lat });
    }
    return byKey.get(key).id;
  };

  for (const f of geojson?.features ?? []) {
    const rings =
      f.geometry.type === "LineString"
        ? [f.geometry.coordinates]
        : f.geometry.coordinates;
    for (const ring of rings) {
      const nodeIds = ring.map(([lng, lat]) => getNode(lng, lat));
      if (nodeIds.length < 2) continue;
      const id = `e${ec++}`;
      edges.set(id, { id, nodeIds, properties: { ...f.properties } });
      for (const nid of nodeIds) link(nodeEdgeIndex, nid, id);
    }
  }

  const nodes = new Map([...byKey.values()].map((n) => [n.id, n]));
  return { nodes, edges, nodeEdgeIndex };
}

export function edgeCoords(nodes, edge) {
  return edge.nodeIds.map((id) => nodes.get(id)).filter(Boolean).map((n) => [n.lng, n.lat]);
}

function closestSegmentIdx(nodeIds, nodes, lng, lat) {
  let best = 0, bestD = Infinity;
  for (let i = 0; i < nodeIds.length - 1; i++) {
    const a = nodes.get(nodeIds[i]);
    const b = nodes.get(nodeIds[i + 1]);
    if (!a || !b) continue;
    const d = ((a.lng + b.lng) / 2 - lng) ** 2 + ((a.lat + b.lat) / 2 - lat) ** 2;
    if (d < bestD) { bestD = d; best = i; }
  }
  return best;
}

// Splits an edge at (lng, lat), on the segment whose midpoint is closest.
// Both halves inherit the parent's properties. Returns { node, edges: [a, b] } or null.
export function splitEdge(net, edgeId, lng, lat, ts = Date.now()) {
  const { nodes, edges, nodeEdgeIndex } = net;
  const edge = edges.get(edgeId);
  if (!edge) return null;

  const idx = closestSegmentIdx(edge.nodeIds, nodes, lng, lat);
  const node = { id: `n_split_${ts}`, lng, lat };
  nodes.set(node.id, node);

  const eA = { id: `e_${ts}a`, nodeIds: [...edge.nodeIds.slice(0, idx + 1), node.id], properties: { ...edge.properties } };
  const eB = { id: `e_${ts}b`, nodeIds: [node.id, ...edge.nodeIds.slice(idx + 1)], properties: { ...edge.properties } };
  edges.delete(edgeId);
  edges.set(eA.id, eA);
  edges.set(eB.id, eB);

  for (const nid of edge.nodeIds) nodeEdgeIndex.get(nid)?.delete(edgeId);
  for (const e of [eA, eB]) for (const nid of e.nodeIds) link(nodeEdgeIndex, nid, e.id);

  return { node, edges: [eA, eB] };
}

// Adds a straight edge between two nodes; Tile2Net calls connectors "sidewalk_connection".
export function joinNodes(net, fromId, toId, id = `e_conn_${Date.now()}`) {
  const edge = { id, nodeIds: [fromId, toId], properties: { f_type: "sidewalk_connection" } };
  net.edges.set(id, edge);
  for (const nid of edge.nodeIds) link(net.nodeEdgeIndex, nid, id);
  return edge;
}

// Removes a node and every edge through it. Returns the removed edge ids.
export function deleteNode(net, nodeId) {
  const { nodes, edges, nodeEdgeIndex } = net;
  const removed = [...(nodeEdgeIndex.get(nodeId) ?? [])];
  for (const eid of removed) {
    for (const nid of edges.get(eid)?.nodeIds ?? []) nodeEdgeIndex.get(nid)?.delete(eid);
    edges.delete(eid);
  }
  nodes.delete(nodeId);
  nodeEdgeIndex.delete(nodeId);
  return removed;
}

export function exportToGeoJSON({ nodes, edges }) {
  const features = [];
  for (const edge of edges.values()) {
    const coords = edgeCoords(nodes, edge);
    if (coords.length < 2) continue;
    features.push({
      type: "Feature",
      properties: edge.properties,
      geometry: { type: "LineString", coordinates: coords },
    });
  }
  return { type: "FeatureCollection", features };
}
