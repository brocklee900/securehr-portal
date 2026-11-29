import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Alert, Button, Card, Col, Empty, Row, Select, Space, Spin, Table, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import { api, TeamDashboard } from "../api";
import { BarRow, ChartCard, fmtInt, fmtMoney, fmtMoneyCompact, HBarChart, LineChart, StatTile } from "../components/charts";

type Pending = NonNullable<TeamDashboard["pending_changes"]>[number];
type Newest = NonNullable<TeamDashboard["newest"]>[number];
type Band = NonNullable<TeamDashboard["salary_bands"]>[number];
type TitleRow = NonNullable<TeamDashboard["by_title"]>[number];

const money = (n: number | null | undefined) => (n == null ? "—" : fmtMoney(n));
const name = (p: { emp_no: number; first_name: string; last_name: string }) =>
  <Link to={`/employees/${p.emp_no}`}>{p.first_name} {p.last_name}</Link>;
const bandLabel = (b: Band) => `$${b.band_from / 1000}K–$${b.band_to / 1000}K`;

const pendingColumns: ColumnsType<Pending> = [
  { title: "Employee", key: "name", render: (_, p) => name(p) },
  { title: "Current", dataIndex: "current_salary", align: "right", render: money },
  { title: "New", dataIndex: "new_salary", align: "right", render: money },
  { title: "From", dataIndex: "effective_date" },
];
const newestColumns: ColumnsType<Newest> = [
  { title: "Employee", key: "name", render: (_, p) => name(p) },
  { title: "Title", dataIndex: "title", render: (t: string | null) => t ?? "—" },
  { title: "Hired", dataIndex: "hire_date" },
];
const bandColumns: ColumnsType<Band> = [
  { title: "Salary band", key: "band", render: (_, b) => `${fmtMoney(b.band_from)} to ${fmtMoney(b.band_to - 1)}` },
  { title: "People", dataIndex: "headcount", align: "right", render: fmtInt },
];
const titleColumns: ColumnsType<TitleRow> = [
  { title: "Job title", dataIndex: "title" },
  { title: "Headcount", dataIndex: "headcount", align: "right", render: fmtInt },
  { title: "Median salary", dataIndex: "median_salary", align: "right", render: money },
];
const hireColumns: ColumnsType<{ year: number; hires: number }> = [
  { title: "Year hired", dataIndex: "year" },
  { title: "People", dataIndex: "hires", align: "right", render: fmtInt },
];

export default function Team() {
  const [deptNo, setDeptNo] = useState<string | undefined>(undefined);
  const [data, setData] = useState<TeamDashboard | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    api.teamDashboard(deptNo).then((d) => { setData(d); setError(""); })
      .catch((e) => setError(`Could not load your team dashboard: ${String(e)}`))
      .finally(() => setLoading(false));
  }, [deptNo]);
  useEffect(load, [load]);

  if (!data) {
    return error ? <Alert type="error" showIcon title={error} />
      : <Spin description="Loading your team…" style={{ display: "block", marginTop: 48 }} />;
  }
  if (data.departments.length === 0) {
    return <Empty style={{ marginTop: 48 }} description={<>
      You don't currently manage a department, so there is no team to show.<br />
      If you should, ask HR to check your manager record and your employee number.
    </>} />;
  }

  const bands: BarRow[] = (data.salary_bands ?? []).map((b) => ({
    key: String(b.band_from), label: bandLabel(b), value: b.headcount,
    display: `${fmtInt(b.headcount)} ${b.headcount === 1 ? "person" : "people"}` }));
  const titles: BarRow[] = (data.by_title ?? []).filter((t) => t.median_salary !== null).map((t) => ({
    key: t.title, label: t.title, value: t.median_salary, display: money(t.median_salary),
    detail: `${fmtInt(t.headcount)} ${t.headcount === 1 ? "person" : "people"}` }));
  const salary = data.salary;
  const pending = data.pending_changes ?? [];

  return (
    <section style={{ opacity: loading ? 0.6 : 1, transition: "opacity 150ms" }}>
      <Space style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }} wrap>
        <h2>My team · {data.dept_name}</h2>
        <Space wrap>
          {data.departments.length > 1 && (
            <Select aria-label="Department" value={data.dept_no} style={{ width: 200 }} onChange={setDeptNo}
              options={data.departments.map((d) => ({ value: d.dept_no, label: d.dept_name }))} />
          )}
          <Typography.Text type="secondary">Current staff as of {data.as_of}</Typography.Text>
          <Button size="small" onClick={load} loading={loading}>Refresh</Button>
        </Space>
      </Space>
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 12 }} />}

      <div className="viz viz-kpis" style={{ marginBottom: 16 }}>
        <StatTile hero label="Team members" value={fmtInt(data.headcount ?? 0)} />
        <StatTile label="Median salary" value={money(salary?.median)} />
        <StatTile label="Middle 50% of salaries"
          value={salary?.p25 == null || salary?.p75 == null ? "—" : `${fmtMoneyCompact(salary.p25)} – ${fmtMoneyCompact(salary.p75)}`}
          hint={salary?.p25 == null || salary?.p75 == null ? undefined : `${fmtMoney(salary.p25)} – ${fmtMoney(salary.p75)}`} />
        <StatTile label="Upcoming salary changes" value={fmtInt(pending.length)}
          hint={pending.length ? `Next on ${pending[0].effective_date}` : "None scheduled"} />
      </div>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <ChartCard title="Salary distribution" subtitle="Team members in each $10K salary band."
            columns={bandColumns} rows={data.salary_bands ?? []} rowKey="band_from">
            {bands.length ? <HBarChart rows={bands} ariaLabel="Team members by salary band" />
              : <Typography.Text type="secondary">No salary data.</Typography.Text>}
          </ChartCard>
        </Col>
        <Col xs={24} lg={12}>
          <ChartCard title="Median salary by job title" columns={titleColumns} rows={data.by_title ?? []} rowKey="title">
            {titles.length ? <HBarChart rows={titles} ariaLabel="Median salary by job title" />
              : <Typography.Text type="secondary">No salary data.</Typography.Text>}
          </ChartCard>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="Upcoming salary changes">
            {pending.length
              ? <Table<Pending> size="small" rowKey="emp_no" columns={pendingColumns} dataSource={pending} pagination={false} />
              : <Typography.Text type="secondary">HR has no salary changes scheduled for your team.</Typography.Text>}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="Newest team members">
            <Table<Newest> size="small" rowKey="emp_no" columns={newestColumns} dataSource={data.newest ?? []} pagination={false} />
          </Card>
        </Col>
        <Col span={24}>
          <ChartCard title="Current team by year hired" subtitle="How long today's team members have been with the company."
            columns={hireColumns} rows={data.hires_by_year ?? []} rowKey="year">
            <LineChart points={(data.hires_by_year ?? []).map((h) => ({ x: h.year, y: h.hires }))}
              ariaLabel="Current team members by year hired" yLabel="People" describe={(p) => `hired in ${p.x}`} />
          </ChartCard>
        </Col>
      </Row>
    </section>
  );
}
