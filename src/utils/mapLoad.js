// MapLibre's isStyleLoaded() is also false while any source is still loading tiles,
// and its "load" event fires only once. So "if (map.isStyleLoaded()) add(); else
// map.once('load', add)" never adds a layer when it runs after "load" while tiles
// are loading (issue #8). Track "load" ourselves instead.
const loadedMaps = new WeakSet();

// Called by useMap's "load" handler, after it has added the photo layer.
export function markMapLoaded(map) {
  loadedMaps.add(map);
}

// Runs fn now if the map has fired "load", otherwise on "load" (after useMap's
// handler, so the layer stacks above the photo layer, as before).
export function whenMapLoaded(map, fn) {
  if (loadedMaps.has(map)) fn();
  else map.once("load", fn);
}
