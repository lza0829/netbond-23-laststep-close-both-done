import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Verify() {
  const [rows, setRows] = useState([]);
  const [sum, setSum] = useState(null);
  const [overlaps, setOverlaps] = useState([]);
  const [duipai, setDuipai] = useState(null);
  const [err, setErr] = useState("");
  const load = () =>
    Promise.all([api("/核读廊"), api("/核读廊/摘要"), api("/核读廊/交错行"), api("/核读廊/对拍")])
      .then(([r, s, o, d]) => { setRows(r); setSum(s); setOverlaps(o); setDuipai(d); })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  return (
    <div className="panel">
      <h2>核读廊</h2>
      {sum && (
        <div className="stats">
          {Object.entries(sum).map(([k, v]) => (
            <div className="stat" key={k}><span>{k}</span><b>{v}</b></div>
          ))}
        </div>
      )}
      {err && <div className="err">{err}</div>}
      <div className="row"><button onClick={load}>刷新</button></div>

      <h3>交错行（末步×关闸 唯一权威裁决）</h3>
      <table>
        <thead><tr><th>裁决</th><th>会话</th><th>权威</th><th>序</th><th>胜方</th><th>结论</th><th>冲突双方</th><th>凭证命运</th><th>时间</th></tr></thead>
        <tbody>
          {overlaps.map((v) => (
            <tr key={v.id}>
              <td className="mono">{v.id}</td>
              <td className="mono">{v.session_id}</td>
              <td>{v.authority}</td>
              <td>{v.ordering}</td>
              <td>{v.winner}</td>
              <td><span className={"pill" + (v.verdict === "作废" ? " bad" : "")}>{v.verdict}</span></td>
              <td className="mono">{(v.冲突双方 || []).join("  vs  ")}</td>
              <td>{v.cred_fate}</td>
              <td className="mono">{v.at}</td>
            </tr>
          ))}
          {overlaps.length === 0 && <tr><td colSpan="9">尚无交错裁决</td></tr>}
        </tbody>
      </table>

      <h3>入网态对拍（同一次刷新联核）</h3>
      {duipai && (
        <>
          <p className="mono">{duipai.刷新时刻} · {duipai.干净 ? "干净" : "有脏行"}</p>
          {(duipai.脏行 || []).map((d, i) => <div className="err" key={i}>{d}</div>)}
          <table>
            <thead><tr><th>设备</th><th>入网态</th><th>灯</th><th>会话</th><th>有效凭证</th><th>最新裁决</th></tr></thead>
            <tbody>
              {duipai.设备对拍.map((r) => (
                <tr key={r.设备}>
                  <td className="mono">{r.设备}</td>
                  <td>{r.入网态}</td>
                  <td>{r.灯}</td>
                  <td className="mono">{(r.会话 || []).join(" ")}</td>
                  <td className="mono">{(r.有效凭证 || []).join(" ")}</td>
                  <td>{r.最新裁决 || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      <h3>投影</h3>
      <table>
        <thead><tr><th>编号</th><th>种类</th><th>引用</th><th>投影</th><th>时间</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="mono">{r.id}</td>
              <td>{r.kind}</td>
              <td className="mono">{r.ref_id}</td>
              <td>{r.projection}</td>
              <td className="mono">{r.at}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
