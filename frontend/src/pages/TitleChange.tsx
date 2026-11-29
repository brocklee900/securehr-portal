import { FormEvent, useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Checkbox, DatePicker, Form, InputNumber, Select, Space, Spin, Typography } from "antd";
import { api, ApiError, SalaryChangeStatus, TitleChangeStatus } from "../api";
import { fromDay, localIsoDate, toDay } from "../dates";

// Same limit as the API (backend/app/routers/hr_admin.py), repeated only for instant feedback; the API decides.
const MAX_SALARY = 1_000_000;
const money = (n: number) => `$${n.toLocaleString()}`;

interface Errors { title?: string; effective_date?: string; salary?: string }

/** HR admins only: change an employee's title (a promotion), optionally with a salary change starting the same day.
 *  Both are saved together or neither is. `onChanged` lets the page reload the employee, titles and salaries. */
export default function TitleChange({ empNo, onChanged }: { empNo: string; onChanged: () => void }) {
  const [status, setStatus] = useState<TitleChangeStatus | null>(null);
  const [salaryStatus, setSalaryStatus] = useState<SalaryChangeStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [title, setTitle] = useState("");
  const [effective, setEffective] = useState("");
  const [withSalary, setWithSalary] = useState(false);
  const [salary, setSalary] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [banner, setBanner] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState("");

  const load = useCallback(() => {
    setLoadError("");
    Promise.all([api.titleChangeStatus(empNo), api.salaryChangeStatus(empNo)])
      .then(([t, s]) => { setStatus(t); setSalaryStatus(s); setEffective(t.earliest_date); })
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : `Could not reach the server: ${String(e)}`));
  }, [empNo]);
  useEffect(load, [load]);

  if (loadError) return <Alert type="error" showIcon title={`Title changes unavailable: ${loadError}`} />;
  if (!status || !salaryStatus) return <Spin description="Loading title change options…" />;

  const currentTitle = status.current?.title;
  const currentSalary = salaryStatus.current?.salary;
  // a raise has its own rules (one pending salary change, after the current salary started)
  const salaryEarliest = salaryStatus.earliest_date;
  const salaryBlocked = salaryStatus.can_change ? null : salaryStatus.reason;

  function validate(): Errors {
    const e: Errors = {};
    if (!title) e.title = "Required";
    if (!effective) e.effective_date = "Required";
    else if (status && (effective < status.earliest_date || effective > status.latest_date)) {
      e.effective_date = `Between ${status.earliest_date} and ${status.latest_date}`;
    } else if (withSalary && effective < salaryEarliest) {
      e.effective_date = `With a salary change, ${salaryEarliest} or later`;
    }
    if (withSalary) {
      const n = Number(salary);
      if (!salary.trim()) e.salary = "Required";
      else if (!Number.isInteger(n) || n < 1 || n > MAX_SALARY) e.salary = `Whole dollars, 1 to ${MAX_SALARY.toLocaleString()}`;
      else if (n === currentSalary) e.salary = "Same as the current salary";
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
      const result = await api.changeTitle(empNo, title, effective, withSalary ? Number(salary) : undefined);
      const when = result.from_date === localIsoDate() ? "effective today" : `taking effect ${result.from_date} (pending)`;
      setDone(`Title changed from ${result.previous.title} to ${result.title}`
        + (result.salary ? `, salary from ${money(result.salary.previous)} to ${money(result.salary.salary)}` : "")
        + `, ${when}.`);
      setTitle(""); setSalary(""); setWithSalary(false); setConfirming(false); setErrors({});
      onChanged();
      load();
    } catch (e) {
      setConfirming(false);
      if (e instanceof ApiError) {
        const { title: t, effective_date: d, salary: s, ...other } = e.fieldErrors;
        setErrors({ title: t, effective_date: d, salary: s });
        setBanner(t || d || s ? "Please correct the highlighted fields." : Object.values(other)[0] ?? e.message);
        if (e.status === 409) load();
      } else {
        setBanner(`Could not reach the server: ${String(e)}`);
      }
    } finally {
      setSubmitting(false);
    }
  }

  const fieldError = (key: keyof Errors) => errors[key]
    ? { validateStatus: "error" as const, help: <span id={`title-change-${key}-error`} role="alert">{errors[key]}</span> }
    : {};

  return (
    <Card title="Change title" size="small" style={{ maxWidth: 560 }}>
      <Space orientation="vertical" size="middle" style={{ display: "flex" }}>
        {done && <Alert type="success" showIcon title={<span role="status">{done}</span>} />}
        {status.pending && (
          <Alert type="info" showIcon title={<>Pending: <strong>{status.pending.title}</strong> from {status.pending.from_date}.</>} />
        )}
        {!status.can_change ? (
          <Alert type="warning" showIcon title={<span role="note">{status.reason}</span>} />
        ) : (
          <Form layout="vertical" component="form" onSubmitCapture={review} noValidate>
            {banner && <Alert type="error" showIcon title={banner} style={{ marginBottom: 12 }} />}
            <Typography.Paragraph>
              Current title: <strong>{currentTitle ?? "none"}</strong>
              {status.current && <> (since {status.current.from_date})</>}
            </Typography.Paragraph>
            <Form.Item label="New title" htmlFor="new_title" required {...fieldError("title")}>
              <Select id="new_title" value={title || undefined} placeholder="Select…" disabled={submitting || confirming}
                status={errors.title ? "error" : undefined}
                onChange={(v: string) => { setTitle(v); setErrors((p) => ({ ...p, title: undefined })); setDone(""); }}
                options={status.titles.map((t) => ({ value: t, label: t }))} />
            </Form.Item>
            <Form.Item label="Takes effect on" htmlFor="title_effective_date" required {...fieldError("effective_date")}
              extra={errors.effective_date ? undefined : "Today or later, up to a year ahead. A later date is a pending change; only one can be pending."}>
              <DatePicker id="title_effective_date" style={{ width: "100%" }} value={toDay(effective)} allowClear={false}
                disabled={submitting || confirming} status={errors.effective_date ? "error" : undefined}
                disabledDate={(d) => { const v = d.format("YYYY-MM-DD"); return v < status.earliest_date || v > status.latest_date; }}
                onChange={(d) => { setEffective(fromDay(d)); setErrors((p) => ({ ...p, effective_date: undefined })); setDone(""); }} />
            </Form.Item>
            <Form.Item extra={salaryBlocked ?? undefined}>
              <Checkbox checked={withSalary} disabled={submitting || confirming || !!salaryBlocked}
                onChange={(e) => { setWithSalary(e.target.checked); setErrors((p) => ({ ...p, salary: undefined, effective_date: undefined })); }}>
                Also change the salary from the same day {currentSalary !== undefined && <>(now {money(currentSalary)})</>}
              </Checkbox>
            </Form.Item>
            {withSalary && (
              <Form.Item label="New salary (USD per year)" htmlFor="title_new_salary" required {...fieldError("salary")}>
                <InputNumber id="title_new_salary" prefix="$" min={1} max={MAX_SALARY} step={1000} style={{ width: "100%" }}
                  value={salary === "" ? null : Number(salary)} disabled={submitting || confirming}
                  status={errors.salary ? "error" : undefined}
                  onChange={(v) => { setSalary(v == null ? "" : String(v)); setErrors((p) => ({ ...p, salary: undefined })); }} />
              </Form.Item>
            )}
            {!confirming ? (
              <Button type="primary" htmlType="submit">Review change</Button>
            ) : (
              <div role="group" aria-label="Confirm title change">
                <Alert type="warning" showIcon style={{ marginBottom: 12 }} title={<>
                  Change title from <strong>{currentTitle ?? "none"}</strong> to <strong>{title}</strong>
                  {withSalary && currentSalary !== undefined && <> and salary from <strong>{money(currentSalary)}</strong> to <strong>{money(Number(salary))}</strong></>},
                  taking effect {effective}?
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
