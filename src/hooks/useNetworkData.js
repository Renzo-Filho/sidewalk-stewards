import { useEffect, useState, useCallback } from "react";

let cachedData = null;
let cachedEtag = null; // the network's ETag on the server, sent back as If-Match on save

export async function postNetwork(geojson) {
  const headers = { "Content-Type": "application/json" };
  if (cachedEtag) headers["If-Match"] = cachedEtag;
  const res = await fetch("/api/save-network", {
    method: "POST",
    headers,
    body: JSON.stringify(geojson),
  });
  if (res.ok) cachedEtag = res.headers.get("ETag");
  return res;
}

export function useNetworkData() {
  const [data, setData] = useState(cachedData);

  const load = useCallback(() => {
    return fetch("/api/data/network", { cache: "no-store" })
      .then((res) => {
        if (!res.ok) throw new Error(`Failed to fetch the network: ${res.status}`);
        cachedEtag = res.headers.get("ETag");
        return res.json();
      })
      .then((fc) => {
        cachedData = fc;
        setData(fc);
        return fc;
      });
  }, []);

  useEffect(() => {
    if (cachedData) {
      setData(cachedData);
      return;
    }
    load().catch((err) => console.error("Failed to load network data:", err));
  }, [load]);

  const reload = useCallback(() => {
    cachedData = null;
    return load();
  }, [load]);

  return { data, reload };
}
