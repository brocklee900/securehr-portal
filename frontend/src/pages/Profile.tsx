import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Alert, Card, Col, Descriptions, Empty, Row, Space, Spin, Table, Tag, Timeline, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import { api, ApiError, Profile as Data, Salary } from "../api";
import { ChartCard, fmtMoney, fmtPct, LineChart, StatTile } from "../components/charts";

const CURRENT = "9999-01-01";
const until = (to: string | null) => (to === null || to === CURRENT ? "present" : to);

/** Whole years between two YYYY-MM-DD dates. */
function yearsBetween(from: string, to: string): number {
  const [y, m, d] = to.split("-").map(Number);
  const [fy, fm, fd] = from.split("-").map(Number);
  return y - fy - (m < fm || (m === fm && d < fd) ? 1 : 0);
}

interface SalaryRow extends Salary { change: number | null; status: "scheduled" | "current" | "past" }

export default function Profile() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<{ status?: number; message: string } | null>(null);

  useEffect(() => {
    api.profile().then(setData)
      .catch((e) => setError(e instanceof ApiError ? { status: e.status, message: e.message } : { message: String(e) }));
  }, []);

  if (error?.status === 404) {
    return <Empty style={{ marginTop: 48 }} description={<>{error.message}<br />If you are an employee, ask HR to link your account.</>} />;
  }
  if (error) return <Alert type="error" showIcon title={`Could not load your profile: ${error.message}`} />;
  if (!data) return <Spin description="Loading your profile…" style={{ display: "block", marginTop: 48 }} />;

  const today = data.as_of;
  // oldest first to work out each change, shown newest first
  const chronological = [...data.salaries].reverse();
  const salaryRows: SalaryRow[] = chronological.map((s, i): SalaryRow => ({
    ...s,
    change: i > 0 ? ((s.salary - chronological[i - 1].salary) / chronological[i - 1].salary) * 100 : null,
    status: s.from_date > today ? "scheduled" : s.to_date > today ? "current" : "past",
  })).reverse();
  const salaryColumns: ColumnsType<SalaryRow> = [
    { title: "Salary", dataIndex: "salary", align: "right", render: fmtMoney },
    { title: "From", dataIndex: "from_date" },
    { title: "To", dataIndex: "to_date", render: until },
    { title: "Change", dataIndex: "change", align: "right", render: (c: number | null) => (c === null ? "—" : fmtPct(c)) },
    { title: "", dataIndex: "status", render: (s: SalaryRow["status"]) =>
      s === "scheduled" ? <Tag color="blue">Scheduled</Tag> : s === "current" ? <Tag>Current</Tag> : null },
  ];
  // one point per year (the latest salary that started in it), for the chart
  const byYear = new Map<number, number>();
  chronological.filter((s) => s.from_date <= today).forEach((s) => byYear.set(Number(s.from_date.slice(0, 4)), s.salary));
  const points = [...byYear].map(([x, y]) => ({ x, y }));
  const first = chronological.find((s) => s.from_date <= today);
  const growth = first && data.salary ? ((data.salary.salary - first.salary) / first.salary) * 100 : null;

  return (
    <section>
      <h2>My profile</h2>
      <Space orientation="vertical" size="middle" style={{ display: "flex" }}>
        {data.pending_salary && (
          <Alert type="info" showIcon title={<>HR has scheduled a salary change to <strong>{fmtMoney(data.pending_salary.salary)}</strong>,
            starting {data.pending_salary.from_date}.</>} />
        )}

        <Card size="small">
          <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 3 }}
            title={<>{data.first_name} {data.last_name} <Typography.Text type="secondary">#{data.emp_no}</Typography.Text></>}
            items={[
              { key: "title", label: "Job title", children: data.title ?? "—" },
              { key: "dept", label: "Department", children: data.dept_name ?? "—" },
              { key: "hired", label: "Hired", children: `${data.hire_date} (${yearsBetween(data.hire_date, today)} years)` },
              { key: "born", label: "Date of birth", children: data.birth_date },
              { key: "gender", label: "Gender", children: data.gender === "F" ? "Female" : data.gender === "M" ? "Male" : data.gender },
              ...(data.manages.length ? [{ key: "manages", label: "Manages", children:
                <Link to="/team">{data.manages.map((d) => d.dept_name).join(", ")}</Link> }] : []),
            ]} />
        </Card>

        <div className="viz viz-kpis">
          <StatTile hero label="Current salary" value={data.salary ? fmtMoney(data.salary.salary) : "—"}
            hint={data.salary ? `Since ${data.salary.from_date}` : "No current salary on record"} />
          <StatTile label="Since your first salary" value={growth === null ? "—" : fmtPct(growth)}
            hint={first ? `From ${fmtMoney(first.salary)} in ${first.from_date.slice(0, 4)}` : undefined} />
          <StatTile label="Salary changes" value={String(Math.max(0, chronological.filter((s) => s.from_date <= today).length - 1))}
            hint="Not counting your starting salary" />
        </div>

        <Row gutter={[16, 16]}>
          <Col span={24}>
            <ChartCard title="Salary over time" subtitle="The salary you started each year with a change on."
              columns={salaryColumns} rows={salaryRows} rowKey="from_date">
              {points.length > 1
                ? <LineChart points={points} ariaLabel="Your salary over time" yLabel="Salary" format={fmtMoney}
                    describe={(p) => `from ${p.x}`} />
                : <Typography.Text type="secondary">Your salary history will appear here once it has changed.</Typography.Text>}
            </ChartCard>
          </Col>
          <Col xs={24} lg={12}>
            <Card size="small" title="Salary history">
              <Table<SalaryRow> size="small" rowKey="from_date" columns={salaryColumns} dataSource={salaryRows} scroll={{ x: "max-content" }}
                pagination={salaryRows.length > 10 ? { pageSize: 10, size: "small" } : false} />
            </Card>
          </Col>
          <Col xs={24} lg={12}>
            <Space orientation="vertical" size="middle" style={{ display: "flex" }}>
              <Card size="small" title="Title history">
                <Timeline items={data.titles.map((t) => ({
                  key: t.from_date + t.title,
                  content: <><strong>{t.title}</strong><br /><Typography.Text type="secondary">{t.from_date} → {until(t.to_date)}</Typography.Text></>,
                }))} />
              </Card>
              <Card size="small" title="Department history">
                <Timeline items={data.departments.map((d) => ({
                  key: d.from_date + d.dept_no,
                  content: <><strong>{d.dept_name}</strong><br /><Typography.Text type="secondary">{d.from_date} → {until(d.to_date)}</Typography.Text></>,
                }))} />
              </Card>
            </Space>
          </Col>
        </Row>
      </Space>
    </section>
  );
}
