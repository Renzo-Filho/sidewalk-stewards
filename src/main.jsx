import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App.jsx";
import { AccountBar } from "./components/AccountBar.jsx";
import { watchSessions } from "./utils/session.js";
import "maplibre-gl/dist/maplibre-gl.css";
import "./index.css";

watchSessions();

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
    <AccountBar />
  </React.StrictMode>
);
