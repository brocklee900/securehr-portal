import { useEffect, useState } from "react";
import { Alert, Button, Col, Row, Space, Spin, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import { api, Dashboard as Data, DashboardDept, DashboardTitle } from "../api";
import { BarRow, ChartCard, DivergingBarChart, fmtInt, fmtMoney, fmtMoneyCompact, fmtPct, HBarChart, LineChart, StatTile } from "../components/charts";

const money = (n: number | null) => (n === null ? "—" : fmtMoney(n));
const range = (lo: number | null, hi: number | null) => (lo === null || hi === null ? "—" : `${fmtMoney(lo)} – ${fmtMoney(hi)}`);
/** Women's median salary relative to men's, in percent (positive: women's median is higher). */
const gap = (female: number | null, male: number | null) => (female === null || male === null || male === 0 ? null : ((female - male) / male) * 100);

const deptColumns: ColumnsType<DashboardDept> = [
  { title: "Department", dataIndex: "dept_name" },
  { title: "Headcount", dataIndex: "headcount", align: "right", render: fmtInt },
  { title: "Median salary", dataIndex: "median_salary", align: "right", render: money },
  { title: "Middle 50%", key: "range", align: "right", render: (_, r) => range(r.p25, r.p75) },
];
const titleColumns: ColumnsType<DashboardTitle> = [
  { title: "Job title", dataIndex: "title" },
  { title: "Headcount", dataIndex: "headcount", align: "right", render: fmtInt },
  { title: "Median salary", dataIndex: "median_salary", align: "right", render: money },
  { title: "Middle 50%", key: "range", align: "right", render: (_, r) => range(r.p25, r.p75) },
];
const genderColumns: ColumnsType<DashboardDept> = [
  { title: "Department", dataIndex: "dept_name" },
  { title: "Women", dataIndex: "female", align: "right", render: fmtInt },
  { title: "Women's median", dataIndex: "female_median", align: "right", render: money },
  { title: "Men", dataIndex: "male", align: "right", render: fmtInt },
  { title: "Men's median", dataIndex: "male_median", align: "right", render: money },
  { title: "Difference", key: "gap", align: "right", render: (_, r) => { const g = gap(r.female_median, r.male_median); return g === null ? "—" : fmtPct(g); } },
];
const hireColumns: ColumnsType<{ year: number; hires: number }> = [
  { title: "Year", dataIndex: "year" },
  { title: "Hires", dataIndex: "hires", align: "right", render: fmtInt },
];

export default function Dashboard() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = () => {
    setLoading(true);
    api.dashboard().then((d) => { setData(d); setError(""); })
      .catch((e) => setError(`Could not load the dashboard: ${String(e)}`))
      .finally(() => setLoading(false));
  };
  useEffect(load, []);

  if (!data) {
    return error ? <Alert type="error" showIcon title={error} />
      : <Spin description="Loading dashboard…" style={{ display: "block", marginTop: 48 }} />;
  }

  const depts = data.by_department;
  const byHeadcount: BarRow[] = depts.map((d) => ({
    key: d.dept_no, label: d.dept_name, value: d.headcount, display: fmtInt(d.headcount),
  }));
  const bySalary: BarRow[] = [...depts].filter((d) => d.median_salary !== null)
    .sort((a, b) => (b.median_salary ?? 0) - (a.median_salary ?? 0))
    .map((d) => ({ key: d.dept_no, label: d.dept_name, value: d.median_salary, display: money(d.median_salary),
      detail: `Middle 50%: ${range(d.p25, d.p75)}` }));
  const byTitle: BarRow[] = data.by_title.filter((t) => t.median_salary !== null)
    .map((t) => ({ key: t.title, label: t.title, value: t.median_salary, display: money(t.median_salary),
      detail: `${fmtInt(t.headcount)} people · middle 50%: ${range(t.p25, t.p75)}` }));
  const gapRows: BarRow[] = depts.map((d) => ({ d, g: gap(d.female_median, d.male_median) }))
    .filter((x): x is { d: DashboardDept; g: number } => x.g !== null)
    .sort((a, b) => b.g - a.g)
    .map(({ d, g }) => ({ key: d.dept_no, label: d.dept_name, value: g, display: fmtPct(g),
      detail: `Women ${money(d.female_median)} (${fmtInt(d.female)}) · men ${money(d.male_median)} (${fmtInt(d.male)})` }));
  const overallGap = gap(data.gender.female_median, data.gender.male_median);

  return (
    <section style={{ opacity: loading ? 0.6 : 1, transition: "opacity 150ms" }}>
      <Space style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
        <h2>HR dashboard</h2>
        <Space>
          <Typography.Text type="secondary">Current staff as of {data.as_of}</Typography.Text>
          <Button size="small" onClick={load} loading={loading}>Refresh</Button>
        </Space>
      </Space>
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 12 }} />}

      <div className="viz viz-kpis" style={{ marginBottom: 16 }}>
        <StatTile hero label="Current employees" value={fmtInt(data.headcount)} hint={`${fmtInt(data.departments)} departments`} />
        <StatTile label="Median salary" value={money(data.salary.median)} hint={`Average ${money(data.salary.mean)}`} />
        <StatTile label="Middle 50% of salaries"
          value={data.salary.p25 === null || data.salary.p75 === null ? "—" : `${fmtMoneyCompact(data.salary.p25)} – ${fmtMoneyCompact(data.salary.p75)}`}
          hint={range(data.salary.p25, data.salary.p75)} />
        <StatTile label="Women's median vs men's" value={overallGap === null ? "—" : fmtPct(overallGap)}
          hint={`${fmtInt(data.gender.female)} women · ${fmtInt(data.gender.male)} men`} />
      </div>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <ChartCard title="Headcount by department" columns={deptColumns} rows={depts} rowKey="dept_no">
            <HBarChart rows={byHeadcount} ariaLabel="Headcount by department" />
          </ChartCard>
        </Col>
        <Col xs={24} lg={12}>
          <ChartCard title="Median salary by department" subtitle="Hover a bar for the middle 50% range."
            columns={deptColumns} rows={depts} rowKey="dept_no">
            <HBarChart rows={bySalary} ariaLabel="Median salary by department" />
          </ChartCard>
        </Col>
        <Col xs={24} lg={12}>
          <ChartCard title="Median salary by job title" columns={titleColumns} rows={data.by_title} rowKey="title">
            <HBarChart rows={byTitle} ariaLabel="Median salary by job title" />
          </ChartCard>
        </Col>
        <Col xs={24} lg={12}>
          <ChartCard title="Women's median salary compared with men's"
            subtitle="By department. Right of the line: women's median is higher; left: lower."
            columns={genderColumns} rows={depts.filter((d) => d.female + d.male > 0)} rowKey="dept_no">
            <DivergingBarChart rows={gapRows} ariaLabel="Women's median salary compared with men's, by department" />
          </ChartCard>
        </Col>
        <Col span={24}>
          <ChartCard title="Hires per year" subtitle="Everyone ever hired, by hire year, including people who have since left."
            columns={hireColumns} rows={data.hires_by_year} rowKey="year">
            <LineChart points={data.hires_by_year.map((h) => ({ x: h.year, y: h.hires }))}
              ariaLabel="Hires per year" yLabel="Hires" describe={(p) => `hired in ${p.x}`} />
          </ChartCard>
        </Col>
      </Row>
    </section>
  );
}
