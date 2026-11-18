import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./styles.css";

class Boundary extends React.Component {
  state = { err: null };
  static getDerivedStateFromError(err) { return { err }; }
  render() {
    if (this.state.err) {
      return (<div style={{ padding: 32 }}><h2>页面出错了</h2><p>{String(this.state.err.message || this.state.err)}</p><button onClick={() => location.reload()}>刷新重试</button></div>);
    }
    return this.props.children;
  }
}

createRoot(document.getElementById("root")).render(<Boundary><App /></Boundary>);
