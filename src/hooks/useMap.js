import { useLayoutEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { tileToLngLatBounds } from "../utils/tileUtils";
import { markMapLoaded } from "../utils/mapLoad";

const MAP_STYLE = {
  version: 8,
  sources: {
    carto: {
      type: "raster",
      tiles: [
        "https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
        "https://b.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
        "https://c.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
        "https://d.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
      ],
      tileSize: 256,
      maxzoom: 19,
      attribution: "© <a href='https://carto.com/'>CARTO</a> © <a href='https://www.openstreetmap.org/copyright'>OpenStreetMap</a>",
    },
  },
  layers: [{ id: "carto", type: "raster", source: "carto" }],
};

// center and zoom come from the city settings (GET /api/config).
export function useMap(center, zoom) {
  // The map is rebuilt only when the values change, not when an equal config
  // arrives again (StrictMode fetches it twice in development): the layer hooks
  // attach to the map once and would stay on a removed one (issue #13).
  const [lon, lat] = center;
  const mapContainerRef = useRef(null);
  const mapRef = useRef(null);

  const [bounds, setBounds] = useState(null);
  const [mapZoom, setMapZoom] = useState(zoom);
  const [mapReady, setMapReady] = useState(false);

  // A layout effect, so the map exists before any effect that adds layers to it runs.
  useLayoutEffect(() => {
    if (mapRef.current) return;

    const map = new maplibregl.Map({
      container: mapContainerRef.current,
      style: MAP_STYLE,
      center: [lon, lat],
      zoom,
    });

    map.addControl(new maplibregl.NavigationControl(), "top-right");

    map.on("error", (e) => {
      console.error("MAP ERROR:", e?.error || e);
    });

    const syncState = () => {
      const b = map.getBounds();
      setBounds({
        west: b.getWest(),
        south: b.getSouth(),
        east: b.getEast(),
        north: b.getNorth(),
      });
      setMapZoom(map.getZoom());
    };

    map.on("load", () => {
      map.addSource("myOrthoTiles", {
        type: "raster",
        tiles: ["/tiles/{z}/{x}/{y}.jpg"],
        tileSize: 256,
        minzoom: 16,
        maxzoom: 19,
      });

      map.addLayer({
        id: "myOrthoLayer",
        type: "raster",
        source: "myOrthoTiles",
        minzoom: 16,
        paint: { "raster-opacity": 1.0 },
      });

      markMapLoaded(map);
      syncState();
    });

    map.on("moveend", syncState);
    map.on("zoomend", syncState);

    mapRef.current = map;
    // For checks of the map's state in the browser (npm run dev only).
    if (import.meta.env.DEV) window.stewardsMap = map;
    // Signals MapView to mount its children (the layer hooks) now, synchronously,
    // after its own map effects, so the layers stack in the same order as before.
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the map is an external object; this state only marks it as created
    setMapReady(true);

    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, [lon, lat, zoom]);

  // The right pane mounts with MapView's children, after the map is built and before
  // the first paint. MapLibre ignores its ResizeObserver's first report, which is that
  // shrink, so the canvas kept the full window width. Resize once the pane is there.
  useLayoutEffect(() => {
    if (mapReady) mapRef.current?.resize();
  }, [mapReady]);

  const flyToTile = (tile) => {
    const map = mapRef.current;
    if (!map) return;

    const [w, s, e, n] = tileToLngLatBounds(tile.x, tile.y, tile.z);
    map.fitBounds([[w, s], [e, n]], {
      padding: 10,
      duration: 600,
      maxZoom: 16.99,
    });
  };

  const fitToTile = (tile) => {
    const map = mapRef.current;
    if (!map) return;

    const [w, s, e, n] = tileToLngLatBounds(tile.x, tile.y, tile.z);
    map.fitBounds([[w, s], [e, n]], {
      padding: 10,
      duration: 600
    });
  };

  return { mapContainerRef, mapRef, mapReady, bounds, mapZoom, flyToTile, fitToTile };
}