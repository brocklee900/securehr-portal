import { useEffect, useState } from "react";
import { Alert, Button, Card, DatePicker, Flex, Segmented, Select, Space, Spin, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import dayjs from "dayjs";
import { api, SearchSloHistory, SearchSloMeasurements, SearchSloPeriod, SearchSloPoint } from "../api";
import { StatTile } from "../components/charts";

const count = (value: number | null) => value === null ? "—" : value.toLocaleString(undefined, { maximumFractionDigits: 1 });
const percent = (value: number | null) => value === null ? "—" : `${(value * 100).toFixed(3)}%`;
const time = (value: string) => new Date(value).toLocaleString();
const statuses = {
  met: { label: "Target met", color: "success" }, below_target: { label: "Below target", color: "error" },
  no_traffic: { label: "No traffic", color: "default" }, unknown: { label: "Unknown / incomplete", color: "warning" },
};
const statusTag = (status: SearchSloMeasurements["status"]) => <Tag color={statuses[status].color}>{statuses[status].label}</Tag>;
const columns: ColumnsType<SearchSloPoint> = [
  { title: "Interval ending", dataIndex: "at", render: time },
  { title: "Status", dataIndex: "status", render: statusTag },
  { title: "Searches ≈", dataIndex: "total", align: "right", render: count },
  { title: "Good ≈", dataIndex: "good", align: "right", render: count },
  { title: "Slow (<500) ≈", dataIndex: "slow", align: "right", render: count },
  { title: "5xx ≈", dataIndex: "server_errors", align: "right", render: count },
  { title: "Good %", dataIndex: "good_ratio", align: "right", render: percent },
];

function OutcomesChart({ data }: { data: SearchSloHistory }) {
  const max = Math.max(1, ...data.points.map((p) => p.status === "unknown" ? 0 : p.total ?? 0));
  const width = 800, height = 250, left = 55, right = 15, top = 15, bottom = 45;
  const plotHeight = height - top - bottom;
  const band = (width - left - right) / data.points.length;
  const colors = { good: "#1677ff", slow: "#b55d00", server_errors: "#c62828" };
  return <>
    <Space wrap style={{ marginBottom: 12 }}>
      <Tag color={colors.good}>Good: &lt;500 and ≤500 ms</Tag><Tag color={colors.slow}>Slow: &lt;500 and &gt;500 ms</Tag>
      <Tag color={colors.server_errors}>5xx (any latency)</Tag><Tag>Gray: unknown · line: no traffic</Tag>
    </Space>
    <svg viewBox={`0 0 ${width} ${height}`} style={{ width: "100%", minWidth: 300 }} role="img"
      aria-label="Estimated search counts over time, stacked by good, slow, and server error outcomes. Use the report table for all values.">
      {[0, 0.5, 1].map((fraction) => {
        const y = top + plotHeight * (1 - fraction);
        return <g key={fraction}><line x1={left} x2={width - right} y1={y} y2={y} stroke="#e7e7e7" />
          <text x={left - 8} y={y + 4} textAnchor="end" fontSize={11} fill="#666">{count(max * fraction)}</text></g>;
      })}
      {data.points.map((point, index) => {
        const x = left + index * band + 1;
        let base = top + plotHeight;
        const description = `${time(point.at)}: ${statuses[point.status].label}; searches ${count(point.total)}, good ${count(point.good)}, slow ${count(point.slow)}, 5xx ${count(point.server_errors)}`;
        return <g key={point.at} tabIndex={0} aria-label={description}>
          <title>{description}</title>
          <rect x={x} y={top} width={Math.max(1, band - 2)} height={plotHeight} fill="transparent" />
          {point.status === "unknown"
            ? <rect x={x} y={top} width={Math.max(1, band - 2)} height={plotHeight} fill="#eee" />
            : point.status === "no_traffic"
              ? <line x1={x} x2={x + band - 2} y1={base} y2={base} stroke="#777" strokeWidth={2} />
              : (["good", "slow", "server_errors"] as const).map((key) => {
                const h = (point[key] ?? 0) / max * plotHeight;
                base -= h;
                return <rect key={key} x={x} y={base} width={Math.max(1, band - 2)} height={h} fill={colors[key]} />;
              })}
        </g>;
      })}
      {[0, 0.25, 0.5, 0.75, 1].map((fraction) => {
        const timestamp = new Date(data.start).getTime() + fraction * (new Date(data.end).getTime() - new Date(data.start).getTime());
        return <text key={fraction} x={left + fraction * (width - left - right)} y={height - 18}
          textAnchor={fraction === 0 ? "start" : fraction === 1 ? "end" : "middle"} fontSize={11} fill="#666">
          {new Date(timestamp).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}
        </text>;
      })}
    </svg>
  </>;
}

function downloadReport(data: SearchSloHistory) {
  const header = "interval_start_utc,interval_end_utc,status,estimated_searches,estimated_good,estimated_slow_non_5xx,estimated_5xx,good_ratio";
  const rows = data.points.map((p) => [new Date(new Date(p.at).getTime() - data.step_seconds * 1000).toISOString(),
    p.at, p.status, p.total, p.good, p.slow, p.server_errors, p.good_ratio].join(","));
  const url = URL.createObjectURL(new Blob([[header, ...rows].join("\r\n")], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = url; anchor.download = `search-slo-${data.period}-${data.end.slice(0, 10)}.csv`; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function SearchSlo() {
  const [period, setPeriod] = useState<SearchSloPeriod>("24h");
  const [end, setEnd] = useState<string>();
  const [reload, setReload] = useState(0);
  const [data, setData] = useState<SearchSloHistory | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [view, setView] = useState<string>("Chart");
  const [sending, setSending] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const [notification, setNotification] = useState<{ type: "success" | "error"; message: string }>();

  useEffect(() => {
    let active = true;
    setLoading(true); setData(null); setError("");
    api.searchSloHistory(period, end).then((result) => { if (active) setData(result); })
      .catch((e) => { if (active) setError(String(e)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [period, end, reload]);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = setTimeout(() => setCooldown((value) => Math.max(0, value - 1)), 1000);
    return () => clearTimeout(timer);
  }, [cooldown]);

  const sendTest = async () => {
    setSending(true); setNotification(undefined);
    try {
      const result = await api.testDiscordAlert();
      setNotification({ type: "success", message: result.message }); setCooldown(result.cooldown_seconds);
    } catch (e) { setNotification({ type: "error", message: String(e) }); }
    finally { setSending(false); }
  };

  return <section>
    <h2>Employee search SLO</h2>
    <Typography.Paragraph>Target: 99.9% of eligible searches return a status below 500 within 500 ms over 30 days.
      Shorter periods show performance against the same target.</Typography.Paragraph>
    <Flex wrap gap={12} align="center" style={{ marginBottom: 16 }}>
      <Select aria-label="Report period" value={period} onChange={setPeriod} style={{ width: 160 }} options={[
        { value: "1h", label: "1 hour" }, { value: "24h", label: "24 hours" },
        { value: "7d", label: "7 days" }, { value: "30d", label: "30 days" },
      ]} />
      <DatePicker showTime aria-label="Report end time" placeholder="Ending now" value={end ? dayjs(end) : null}
        onChange={(value) => setEnd(value?.toISOString())} maxDate={dayjs()}
        minDate={dayjs().subtract(35, "day")} />
      <Button loading={loading} onClick={() => setReload((value) => value + 1)}>Refresh report</Button>
      <Button disabled={!data || loading} onClick={() => data && downloadReport(data)}>Download CSV</Button>
    </Flex>
    {error && <Alert type="error" showIcon title="Could not load search history" description={error} />}
    {loading && <div style={{ padding: 32, textAlign: "center" }}><Spin aria-label="Loading search history" /></div>}
    {data && <Space orientation="vertical" size={16} style={{ display: "flex" }}>
      <Typography.Text type="secondary">{time(data.start)} – {time(data.end)} · {data.step_seconds / 60}-minute intervals · Times shown in your local timezone</Typography.Text>
      {data.summary.status === "unknown" && <Alert type="warning" showIcon title="This period has incomplete telemetry."
        description="Missing history, collection outages or parsing errors prevent a reliable SLO result. Unknown intervals are gray; they are not counted as successes." />}
      {data.summary.status === "no_traffic" && <Alert type="info" showIcon title="No eligible searches in this period. Compliance is unknown until there is traffic." />}
      <div className="viz viz-kpis">
        <StatTile label="Eligible searches (estimated)" value={count(data.summary.total)} />
        <StatTile label="Good searches" value={percent(data.summary.good_ratio)} hint="Target ≥99.900%" />
        <StatTile label="Bad searches (estimated)" value={count(data.summary.bad)} hint="Slow or 5xx, counted once" />
        <StatTile label="Period error budget remaining" value={data.summary.error_budget_remaining_ratio === null ? "—" : `${(data.summary.error_budget_remaining_ratio * 100).toFixed(1)}%`}
          hint="Negative means the period's budget is exhausted" />
      </div>
      <Card size="small" title={<Space wrap>Search outcomes over time {statusTag(data.summary.status)}</Space>}
        extra={<Segmented aria-label="Search history view" options={["Chart", "Report"]} value={view} onChange={setView} />}>
        {view === "Chart" ? <OutcomesChart data={data} /> : <Table<SearchSloPoint> rowKey="at" size="small"
          columns={columns} dataSource={data.points} scroll={{ x: "max-content" }} pagination={{ pageSize: 12, showSizeChanger: false }} />}
        <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
          Counts are estimates from sampled counters. Missing data stays unknown; no traffic does not mean 100% success.
          The period summary is calculated across the full interval. Up to 35 days of history is retained.
        </Typography.Paragraph>
      </Card>
    </Space>}
    <Card size="small" title="Discord delivery test" style={{ marginTop: 20 }}>
      <Typography.Paragraph>Sends a clearly labeled test through the configured Discord receiver and mentions the on-call engineer.
        The test expires after one minute. Allow about 10 seconds for delivery.</Typography.Paragraph>
      <Button onClick={sendTest} loading={sending} disabled={cooldown > 0}>
        {cooldown > 0 ? `Send another test in ${cooldown}s` : "Send test alert to Discord"}
      </Button>
      {notification && <Alert style={{ marginTop: 12 }} showIcon type={notification.type} title={notification.message} />}
    </Card>
  </section>;
}
