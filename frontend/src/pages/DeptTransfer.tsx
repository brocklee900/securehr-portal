import { FormEvent, useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, DatePicker, Form, Select, Space, Spin, Typography } from "antd";
import { api, ApiError, TransferStatus } from "../api";
import { fromDay, localIsoDate, toDay } from "../dates";

interface Errors { dept_no?: string; effective_date?: string }

/** HR admins only: move an employee to another department. Who can see their salary follows the department in effect,
 *  so a scheduled transfer moves that on its start date. `onChanged` lets the page reload the employee. */
export default function DeptTransfer({ empNo, onChanged }: { empNo: string; onChanged: () => void }) {
  const [status, setStatus] = useState<TransferStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [deptNo, setDeptNo] = useState("");
  const [effective, setEffective] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [banner, setBanner] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState("");

  const load = useCallback(() => {
    setLoadError("");
    api.transferStatus(empNo)
      .then((s) => { setStatus(s); setEffective(s.earliest_date); })
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : `Could not reach the server: ${String(e)}`));
  }, [empNo]);
  useEffect(load, [load]);

  if (loadError) return <Alert type="error" showIcon title={`Transfers unavailable: ${loadError}`} />;
  if (!status) return <Spin description="Loading transfer options…" />;

  const target = status.departments.find((d) => d.dept_no === deptNo);

  function validate(): Errors {
    const e: Errors = {};
    if (!deptNo) e.dept_no = "Required";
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
      const result = await api.transfer(empNo, deptNo, effective);
      const when = result.from_date === localIsoDate() ? "effective today" : `taking effect ${result.from_date} (pending)`;
      setDone(`Moved from ${result.previous.dept_name} to ${result.dept_name}, ${when}.`);
      setDeptNo(""); setConfirming(false); setErrors({});
      onChanged();
      load();
    } catch (e) {
      setConfirming(false);
      if (e instanceof ApiError) {
        const { dept_no: d, effective_date: t, ...other } = e.fieldErrors;
        setErrors({ dept_no: d, effective_date: t });
        setBanner(d || t ? "Please correct the highlighted fields." : Object.values(other)[0] ?? e.message);
        if (e.status === 409) load();
      } else {
        setBanner(`Could not reach the server: ${String(e)}`);
      }
    } finally {
      setSubmitting(false);
    }
  }

  const fieldError = (key: keyof Errors) => errors[key]
    ? { validateStatus: "error" as const, help: <span id={`transfer-${key}-error`} role="alert">{errors[key]}</span> }
    : {};

  return (
    <Card title="Transfer department" size="small" style={{ maxWidth: 560 }}>
      <Space orientation="vertical" size="middle" style={{ display: "flex" }}>
        {done && <Alert type="success" showIcon title={<span role="status">{done}</span>} />}
        {status.pending && (
          <Alert type="info" showIcon title={<>Pending: moving to <strong>{status.pending.dept_name}</strong> from {status.pending.from_date}.</>} />
        )}
        {!status.can_change ? (
          <Alert type="warning" showIcon title={<span role="note">{status.reason}</span>} />
        ) : (
          <Form layout="vertical" component="form" onSubmitCapture={review} noValidate>
            {banner && <Alert type="error" showIcon title={banner} style={{ marginBottom: 12 }} />}
            <Typography.Paragraph>
              Current department: <strong>{status.current?.dept_name ?? "none"}</strong>
              {status.current && <> (since {status.current.from_date})</>}
            </Typography.Paragraph>
            <Form.Item label="New department" htmlFor="new_dept" required {...fieldError("dept_no")}>
              <Select id="new_dept" value={deptNo || undefined} placeholder="Select…" disabled={submitting || confirming}
                status={errors.dept_no ? "error" : undefined}
                onChange={(v: string) => { setDeptNo(v); setErrors((p) => ({ ...p, dept_no: undefined })); setDone(""); }}
                options={status.departments.map((d) => ({ value: d.dept_no, label: d.dept_name }))} />
            </Form.Item>
            <Form.Item label="Takes effect on" htmlFor="transfer_effective_date" required {...fieldError("effective_date")}
              extra={errors.effective_date ? undefined : "Today or later, up to a year ahead. Their new manager sees their salary from this date."}>
              <DatePicker id="transfer_effective_date" style={{ width: "100%" }} value={toDay(effective)} allowClear={false}
                disabled={submitting || confirming} status={errors.effective_date ? "error" : undefined}
                disabledDate={(d) => { const v = d.format("YYYY-MM-DD"); return v < status.earliest_date || v > status.latest_date; }}
                onChange={(d) => { setEffective(fromDay(d)); setErrors((p) => ({ ...p, effective_date: undefined })); setDone(""); }} />
            </Form.Item>
            {!confirming ? (
              <Button type="primary" htmlType="submit">Review transfer</Button>
            ) : (
              <div role="group" aria-label="Confirm transfer">
                <Alert type="warning" showIcon style={{ marginBottom: 12 }} title={<>
                  Move from <strong>{status.current?.dept_name ?? "none"}</strong> to <strong>{target?.dept_name}</strong>,
                  taking effect {effective}?
                </>} />
                <Space>
                  <Button type="primary" onClick={confirm} loading={submitting}>{submitting ? "Saving…" : "Confirm transfer"}</Button>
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
