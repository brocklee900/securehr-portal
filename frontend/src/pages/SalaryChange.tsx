import { FormEvent, useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, DatePicker, Form, InputNumber, Space, Spin, Typography } from "antd";
import { api, ApiError, SalaryChangeStatus } from "../api";
import { fromDay, localIsoDate, toDay } from "../dates";

// Same limit as the API (backend/app/routers/hr_admin.py), repeated only for instant feedback; the API decides.
const MAX_SALARY = 1_000_000;

const money = (n: number) => `$${n.toLocaleString()}`;

interface Errors { salary?: string; effective_date?: string }

/** HR admins only: change an employee's salary. Shown on the employee page under the salary history.
 *  `onChanged` lets the page reload the history after a change; a new `refreshKey` reloads this box (for example
 *  after a promotion that included a raise). */
export default function SalaryChange({ empNo, onChanged, refreshKey = 0 }: { empNo: string; onChanged: () => void; refreshKey?: number }) {
  const [status, setStatus] = useState<SalaryChangeStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [salary, setSalary] = useState("");
  const [effective, setEffective] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [banner, setBanner] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState("");

  const load = useCallback(() => {
    setLoadError("");
    api.salaryChangeStatus(empNo)
      .then((s) => { setStatus(s); setEffective(s.earliest_date); })
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : `Could not reach the server: ${String(e)}`));
  }, [empNo]);

  useEffect(load, [load, refreshKey]);

  if (loadError) return <Alert type="error" showIcon title={`Salary changes unavailable: ${loadError}`} />;
  if (!status) return <Spin description="Loading salary change options…" />;

  const current = status.current?.salary;

  function validate(): Errors {
    const e: Errors = {};
    const n = Number(salary);
    if (!salary.trim()) e.salary = "Required";
    else if (!Number.isInteger(n) || n < 1 || n > MAX_SALARY) e.salary = `Whole dollars, 1 to ${MAX_SALARY.toLocaleString()}`;
    else if (n === current) e.salary = "Same as the current salary";
    if (!effective) e.effective_date = "Required";
    else if (status && (effective < status.earliest_date || effective > status.latest_date)) {
      e.effective_date = `Between ${status.earliest_date} and ${status.latest_date}`;
    }
    return e;
  }

  function review(event: FormEvent) {
    event.preventDefault();
    const problems = validate();
    setErrors(problems);
    setBanner(Object.keys(problems).length ? "Please correct the highlighted fields." : "");
    setConfirming(!Object.keys(problems).length);
  }

  async function confirm() {
    if (submitting) return;
    setSubmitting(true);
    setBanner("");
    try {
      const result = await api.changeSalary(empNo, Number(salary), effective);
      const when = result.from_date === localIsoDate() ? "effective today" : `taking effect ${result.from_date} (pending)`;
      setDone(`Salary changed from ${money(result.previous.salary)} to ${money(result.salary)}, ${when}.`);
      setSalary(""); setConfirming(false); setErrors({});
      onChanged();
      load();
    } catch (e) {
      setConfirming(false);
      if (e instanceof ApiError) {
        const { salary: s, effective_date: d, ...other } = e.fieldErrors;
        setErrors({ salary: s, effective_date: d });
        setBanner(s || d ? "Please correct the highlighted fields." : Object.values(other)[0] ?? e.message);
        if (e.status === 409) load();   // the salary changed meanwhile (e.g. now pending): refresh the status
      } else {
        setBanner(`Could not reach the server: ${String(e)}`);
      }
    } finally {
      setSubmitting(false);
    }
  }

  const change = current ? ((Number(salary) - current) / current) * 100 : null;

  return (
    <Card title="Change salary" size="small" style={{ maxWidth: 560 }}>
      <Space orientation="vertical" size="middle" style={{ display: "flex" }}>
        {done && <Alert type="success" showIcon title={<span role="status">{done}</span>} />}
        {status.pending && (
          <Alert type="info" showIcon
            title={<>Pending: <strong>{money(status.pending.salary)}</strong> from {status.pending.from_date}.</>} />
        )}
        {!status.can_change ? (
          <Alert type="warning" showIcon title={<span role="note">{status.reason}</span>} />
        ) : (
          <Form layout="vertical" component="form" onSubmitCapture={review} noValidate>
            {banner && <Alert type="error" showIcon title={banner} style={{ marginBottom: 12 }} />}
            <Typography.Paragraph>
              Current salary: <strong>{current !== undefined ? money(current) : "none"}</strong>
              {status.current && <> (since {status.current.from_date})</>}
            </Typography.Paragraph>
            <Form.Item label="New salary (USD per year)" htmlFor="new_salary" required
              validateStatus={errors.salary ? "error" : undefined}
              help={errors.salary ? <span id="new_salary-error" role="alert">{errors.salary}</span> : undefined}>
              <InputNumber id="new_salary" prefix="$" min={1} max={MAX_SALARY} step={1000} style={{ width: "100%" }}
                value={salary === "" ? null : Number(salary)} disabled={submitting || confirming}
                status={errors.salary ? "error" : undefined}
                aria-invalid={errors.salary ? true : undefined} aria-describedby={errors.salary ? "new_salary-error" : undefined}
                onChange={(value) => { setSalary(value == null ? "" : String(value)); setErrors((p) => ({ ...p, salary: undefined })); setDone(""); }} />
            </Form.Item>
            <Form.Item label="Takes effect on" htmlFor="effective_date" required
              validateStatus={errors.effective_date ? "error" : undefined}
              help={errors.effective_date ? <span id="effective_date-error" role="alert">{errors.effective_date}</span> : undefined}
              extra={errors.effective_date ? undefined : <span id="effective_date-hint">Today or later, up to a year ahead. A later date is a pending change; only one can be pending.</span>}>
              <DatePicker id="effective_date" style={{ width: "100%" }} value={toDay(effective)} allowClear={false}
                disabled={submitting || confirming} status={errors.effective_date ? "error" : undefined}
                disabledDate={(d) => { const v = d.format("YYYY-MM-DD"); return v < status.earliest_date || v > status.latest_date; }}
                aria-invalid={errors.effective_date ? true : undefined}
                aria-describedby={errors.effective_date ? "effective_date-error" : "effective_date-hint"}
                onChange={(d) => { setEffective(fromDay(d)); setErrors((p) => ({ ...p, effective_date: undefined })); setDone(""); }} />
            </Form.Item>
            {!confirming ? (
              <Button type="primary" htmlType="submit">Review change</Button>
            ) : (
              <div role="group" aria-label="Confirm salary change">
                <Alert type="warning" showIcon style={{ marginBottom: 12 }} title={<>
                  Change salary from <strong>{current !== undefined ? money(current) : "none"}</strong> to{" "}
                  <strong>{money(Number(salary))}</strong>
                  {change !== null && <> ({change >= 0 ? "+" : ""}{change.toFixed(1)}%)</>}, taking effect {effective}?
                </>} />
                <Space>
                  <Button type="primary" onClick={confirm} loading={submitting}>{submitting ? "Saving…" : "Confirm change"}</Button>
                  <Button onClick={() => setConfirming(false)} disabled={submitting}>Back</Button>
                </Space>
              </div>
            )}
          </Form>
        )}
      </Space>
    </Card>
  );
}
