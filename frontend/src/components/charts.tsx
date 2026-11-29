/* Small chart kit for the HR dashboard: stat tiles, ranked horizontal bars, diverging bars and a line chart, each in a
   card with a Chart / Table toggle so no value is only reachable by hovering. Marks follow one spec: bars at most
   24px thick with a 4px rounded data end and a square baseline, 2px lines with a 10% area wash, hairline grid. */
import { KeyboardEvent, PointerEvent, ReactNode, useEffect, useRef, useState } from "react";
import { Card, Segmented, Table, Tooltip, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import "./charts.css";

export const fmtInt = (n: number) => n.toLocaleString();
export const fmtMoney = (n: number) => `$${Math.round(n).toLocaleString()}`;
/** Stat-tile money: compact from $10,000 ($58.3K, $1.2M). */
export const fmtMoneyCompact = (n: number) =>
  n >= 1e6 ? `$${(n / 1e6).toFixed(1)}M` : n >= 1e4 ? `$${(n / 1e3).toFixed(1)}K` : fmtMoney(n);
/** Signed percent to one decimal; a value that rounds to zero shows as 0.0% (never -0.0%). */
export const fmtPct = (n: number) => {
  const r = Math.round(n * 10) / 10;
  return `${r > 0 ? "+" : r < 0 ? "−" : ""}${Math.abs(r).toFixed(1)}%`;
};
/** Axis ticks: in full under 10,000, compact from there (one style per axis). */
const fmtTick = (n: number, max: number) => (n !== 0 && max >= 10_000 ? `${n / 1000}K` : n.toLocaleString());

/** Round tick values from 0 up to at least `max`: steps of 1, 2 or 5 times a power of ten. */
export function niceTicks(max: number, target = 4): number[] {
  if (!(max > 0)) return [0, 1];
  const raw = max / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
  const ticks: number[] = [];
  for (let v = 0; v < max + step / 2; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
  if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

/* ---------- Figures ---------- */

export function StatTile({ label, value, hint, hero = false }: { label: string; value: string; hint?: string; hero?: boolean }) {
  return (
    <Card size="small">
      <div className="viz-tile-label">{label}</div>
      <div className={hero ? "viz-tile-value hero" : "viz-tile-value"}>{value}</div>
      {hint && <div className="viz-tile-hint">{hint}</div>}
    </Card>
  );
}

/* ---------- Card with a table-view twin ---------- */

export function ChartCard<T extends object>({ title, subtitle, columns, rows, rowKey, children }: {
  title: string; subtitle?: ReactNode; columns: ColumnsType<T>; rows: T[]; rowKey: keyof T & string; children: ReactNode;
}) {
  const [view, setView] = useState<"Chart" | "Table">("Chart");
  return (
    <Card size="small" title={title}
      extra={<Segmented size="small" options={["Chart", "Table"]} value={view} aria-label={`${title}: view`}
        onChange={(v) => setView(v as "Chart" | "Table")} />}>
      {subtitle && <Typography.Paragraph type="secondary" style={{ marginTop: -4 }}>{subtitle}</Typography.Paragraph>}
      {view === "Chart"
        ? <div className="viz">{children}</div>
        : <Table<T> size="small" columns={columns} dataSource={rows} rowKey={rowKey} pagination={false} scroll={{ x: "max-content" }} />}
    </Card>
  );
}

/** Tooltip body: the value leads, the label follows. */
function Tip({ value, label, extra }: { value: string; label: string; extra?: ReactNode }) {
  return <div><strong>{value}</strong> <span style={{ opacity: 0.85 }}>{label}</span>{extra && <div>{extra}</div>}</div>;
}

/* ---------- Ranked horizontal bars (one series, one colour) ---------- */

export interface BarRow { key: string; label: string; value: number | null; display: string; detail?: ReactNode }

export function HBarChart({ rows, ariaLabel }: { rows: BarRow[]; ariaLabel: string }) {
  const max = Math.max(0, ...rows.map((r) => r.value ?? 0));
  return (
    <div className="viz-hbars" role="list" aria-label={ariaLabel}>
      {rows.map((r) => {
        const ratio = max > 0 && r.value ? r.value / max : 0;
        return (
          <div className="viz-row" role="listitem" key={r.key}>
            <div className="viz-hbar-name">{r.label}</div>
            <Tooltip title={<Tip value={r.display} label={r.label} extra={r.detail} />} placement="top">
              <div className="viz-hbar-track viz-focus" tabIndex={0} aria-label={`${r.label}: ${r.display}`}>
                {ratio > 0 && <div className="viz-hbar" style={{ width: `max(2px, calc((100% - 96px) * ${ratio}))` }} />}
                <span className="viz-hbar-value">{r.display}</span>
              </div>
            </Tooltip>
          </div>
        );
      })}
    </div>
  );
}

/* ---------- Diverging bars around zero (blue above, red below) ---------- */

export function DivergingBarChart({ rows, ariaLabel }: { rows: BarRow[]; ariaLabel: string }) {
  const max = Math.max(0, ...rows.map((r) => Math.abs(r.value ?? 0)));
  return (
    <div className="viz-div" role="list" aria-label={ariaLabel}>
      {rows.map((r) => {
        const v = r.value ?? 0;
        const width = `max(2px, calc((100% - 64px) * ${max > 0 ? Math.abs(v) / max : 0}))`;
        const tip = <Tip value={r.display} label={r.label} extra={r.detail} />;
        return (
          <div className="viz-row" role="listitem" key={r.key}>
            <div className="viz-hbar-name">{r.label}</div>
            <Tooltip title={tip} placement="top">
              <div className="viz-div-neg viz-focus" tabIndex={v < 0 ? 0 : -1} aria-label={`${r.label}: ${r.display}`}>
                {v < 0 && <><span className="viz-hbar-value">{r.display}</span><div className="viz-hbar" style={{ width }} /></>}
              </div>
            </Tooltip>
            <Tooltip title={tip} placement="top">
              <div className="viz-div-pos viz-focus" tabIndex={v >= 0 ? 0 : -1} aria-label={`${r.label}: ${r.display}`}>
                {v > 0 && <div className="viz-hbar" style={{ width }} />}
                {v >= 0 && <span className="viz-hbar-value" style={{ marginLeft: v === 0 ? 8 : 0 }}>{r.display}</span>}
              </div>
            </Tooltip>
          </div>
        );
      })}
    </div>
  );
}

/* ---------- Line over time (one series) with a crosshair ---------- */

function useWidth<T extends HTMLElement>(): [React.RefObject<T>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(600);
  useEffect(() => {
    if (!ref.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(240, Math.floor(entry.contentRect.width))));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

export function LineChart({ points, ariaLabel, yLabel, describe, format = fmtInt }: {
  points: { x: number; y: number }[]; ariaLabel: string; yLabel: string; describe: (p: { x: number; y: number }) => string;
  format?: (n: number) => string;   // how values read in the tooltip and the peak label (axis ticks stay compact)
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [active, setActive] = useState<number | null>(null);
  const height = 220;
  const m = { l: 44, r: 16, t: 34, b: 26 };   // top margin holds the axis title and the peak label
  if (points.length === 0) return <Typography.Text type="secondary">No data.</Typography.Text>;

  const xMin = points[0].x, xMax = points[points.length - 1].x;
  const yMax = Math.max(...points.map((p) => p.y));
  const yTicks = niceTicks(yMax);
  const yTop = yTicks[yTicks.length - 1];
  const sx = (x: number) => m.l + (xMax === xMin ? 0.5 : (x - xMin) / (xMax - xMin)) * (width - m.l - m.r);
  const sy = (y: number) => m.t + (1 - y / yTop) * (height - m.t - m.b);
  const line = points.map((p, i) => `${i ? "L" : "M"}${sx(p.x)},${sy(p.y)}`).join("");
  const area = `${line}L${sx(xMax)},${sy(0)}L${sx(xMin)},${sy(0)}Z`;
  const span = xMax - xMin;
  const xStep = [1, 2, 5, 10, 20].find((s) => span / s <= 8) ?? 50;
  const xTicks = points.filter((p) => (p.x - xMin) % xStep === 0).map((p) => p.x);
  const peak = points.reduce((a, b) => (b.y > a.y ? b : a));

  const nearest = (clientX: number, rect: DOMRect) => {
    const x = clientX - rect.left;
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(sx(p.x) - x) < Math.abs(sx(points[best].x) - x)) best = i; });
    return best;
  };
  const onMove = (e: PointerEvent<SVGSVGElement>) => setActive(nearest(e.clientX, e.currentTarget.getBoundingClientRect()));
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    setActive((a) => Math.min(points.length - 1, Math.max(0, (a ?? points.length - 1) + (e.key === "ArrowRight" ? 1 : -1))));
  };
  const a = active === null ? null : points[active];

  return (
    <div className="viz-line" ref={ref}>
      <svg width={width} height={height} role="img" tabIndex={0} aria-label={`${ariaLabel}. Use the left and right arrow keys to read values.`}
        onPointerMove={onMove} onPointerLeave={() => setActive(null)} onKeyDown={onKey}
        onFocus={() => setActive(points.length - 1)} onBlur={() => setActive(null)}>
        {yTicks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={sy(t)} y2={sy(t)} stroke={t === 0 ? "var(--viz-axis)" : "var(--viz-grid)"} strokeWidth={1} />
            <text className="viz-tick" x={m.l - 8} y={sy(t)} dy="0.32em" textAnchor="end">{fmtTick(t, yTop)}</text>
          </g>
        ))}
        {xTicks.map((t) => <text key={t} className="viz-tick" x={sx(t)} y={height - 6} textAnchor="middle">{t}</text>)}
        <text className="viz-tick" x={0} y={12}>{yLabel}</text>
        <path d={area} fill="var(--viz-series)" opacity={0.1} />
        <path d={line} fill="none" stroke="var(--viz-series)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {/* label the extreme only, never every point */}
        <circle cx={sx(peak.x)} cy={sy(peak.y)} r={4} fill="var(--viz-series)" stroke="#fff" strokeWidth={2} />
        <text className="viz-tick" x={sx(peak.x) + (sx(peak.x) < m.l + 40 ? 8 : sx(peak.x) > width - m.r - 40 ? -8 : 0)}
          y={sy(peak.y) - 10} style={{ fill: "var(--viz-text)" }}
          textAnchor={sx(peak.x) < m.l + 40 ? "start" : sx(peak.x) > width - m.r - 40 ? "end" : "middle"}>
          {format(peak.y)}
        </text>
        {a && (
          <g>
            <line x1={sx(a.x)} x2={sx(a.x)} y1={m.t} y2={sy(0)} stroke="var(--viz-axis)" strokeWidth={1} />
            <circle cx={sx(a.x)} cy={sy(a.y)} r={4} fill="var(--viz-series)" stroke="#fff" strokeWidth={2} />
          </g>
        )}
      </svg>
      {a && (
        <div className="viz-tooltip" role="status" style={{ left: sx(a.x), top: Math.max(0, sy(a.y) - 12) }}>
          <span className="key" /><strong>{format(a.y)}</strong> <span>{describe(a)}</span>
        </div>
      )}
    </div>
  );
}
