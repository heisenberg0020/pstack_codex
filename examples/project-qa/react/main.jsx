import React, { useState, useEffect } from "react";
export default function Counter() {
  const [count, setCount] = useState(0);
  const [ready, setReady] = useState(false);
  useEffect(() => setReady(true), []);
  return <><button disabled={!ready} id="increment" onClick={() => setCount(x => x + 1)}>Increment</button><span id="count">{count}</span></>;
}
import { createRoot } from "react-dom/client";
createRoot(document.querySelector("#root")).render(<Counter/>);
