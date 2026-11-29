import { FormEvent, useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, DatePicker, Form, Select, Space, Spin, Typography } from "antd";
import { api, ApiError, OffboardingStatus } from "../api";
import { fromDay, localIsoDate, toDay } from "../dates";

interface Errors { leave_date?: string; reason?: string }

function Checklist({ items }: { items: string[] }) {
  return (
    <div>
      <Typography.Text strong>For IT (outside the portal):</Typography.Text>
      <ol style={{ margin: "4px 0 0", paddingLeft: 20 }}>{items.map((item) => <li key={item}>{item}</li>)}</ol>
    </div>
  );
}

/** HR admins only: record that an employee leaves. Their department, title and salary end on the leaving date and
 *  the portal stops letting them in from then; the checklist covers what IT must do elsewhere. */
export default function Offboarding({ empNo, onChanged }: { empNo: string; onChanged: () => void }) {
  const [status, setStatus] = useState<OffboardingStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [leaveDate, setLeaveDate] = useState("");
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [banner, setBanner] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(() => {
    setLoadError("");
    api.offboardingStatus(empNo)
      .then((s) => { setStatus(s); if (s.earliest_date) setLeaveDate(s.earliest_date); })
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : `Could not reach the server: ${String(e)}`));
  }, [empNo]);
  useEffect(load, [load]);

  if (loadError) return <Alert type="error" showIcon title={`Offboarding unavailable: ${loadError}`} />;
  if (!status) return <Spin description="Loading offboarding…" />;

  const reasonLabel = (key: string) => status.reasons[key] ?? key;

  if (status.departure) {
    const d = status.departure;
    const past = d.leave_date <= localIsoDate();
    return (
      <Card title="Offboarding" size="small" style={{ maxWidth: 560 }}>
        <Space orientation="vertical" size="middle" style={{ display: "flex" }}>
          <Alert type={past ? "info" : "warning"} showIcon title={<span role="status">
            {past ? "Left on" : "Leaving on"} <strong>{d.leave_date}</strong> ({reasonLabel(d.reason)}), recorded by {d.recorded_by}.
            {!past && " Until then nothing changes; on that date their department, title and salary end and portal access closes."}
          </span>} />
          {status.checklist && <Checklist items={status.checklist} />}
        </Space>
      </Card>
    );
  }

  function validate(): Errors {
    const e: Errors = {};
    if (!leaveDate) e.leave_date = "Required";
    else if (status?.earliest_date && status.latest_date && (leaveDate < status.earliest_date || leaveDate > status.latest_date)) {
      e.leave_date = `Between ${status.earliest_date} and ${status.latest_date}`;
    }
    if (!reason) e.reason = "Required";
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
      await api.offboard(empNo, leaveDate, reason);
      setConfirming(false);
      onChanged();
      load();   // shows the recorded departure and the checklist
    } catch (e) {
      setConfirming(false);
      if (e instanceof ApiError) {
        const { leave_date: l, reason: r, ...other } = e.fieldErrors;
        setErrors({ leave_date: l, reason: r });
        setBanner(l || r ? "Please correct the highlighted fields." : Object.values(other)[0] ?? e.message);
        if (e.status === 409) load();
      } else {
        setBanner(`Could not reach the server: ${String(e)}`);
      }
    } finally {
      setSubmitting(false);
    }
  }

  const fieldError = (key: keyof Errors) => errors[key]
    ? { validateStatus: "error" as const, help: <span id={`offboard-${key}-error`} role="alert">{errors[key]}</span> }
    : {};

  return (
    <Card title="Offboarding" size="small" style={{ maxWidth: 560 }}>
      {!status.can_offboard ? (
        <Alert type="warning" showIcon title={<span role="note">{status.reason}</span>} />
      ) : (
        <Form layout="vertical" component="form" onSubmitCapture={review} noValidate>
          {banner && <Alert type="error" showIcon title={banner} style={{ marginBottom: 12 }} />}
          <Form.Item label="Leaving date" htmlFor="leave_date" required {...fieldError("leave_date")}
            extra={errors.leave_date ? undefined : "Their first day no longer employed. Today or later, up to a year ahead."}>
            <DatePicker id="leave_date" style={{ width: "100%" }} value={toDay(leaveDate)} allowClear={false}
              disabled={submitting || confirming} status={errors.leave_date ? "error" : undefined}
              disabledDate={(d) => { const v = d.format("YYYY-MM-DD"); return v < (status.earliest_date ?? "") || v > (status.latest_date ?? ""); }}
              onChange={(d) => { setLeaveDate(fromDay(d)); setErrors((p) => ({ ...p, leave_date: undefined })); }} />
          </Form.Item>
          <Form.Item label="Reason" htmlFor="leave_reason" required {...fieldError("reason")}>
            <Select id="leave_reason" value={reason || undefined} placeholder="Select…" disabled={submitting || confirming}
              status={errors.reason ? "error" : undefined}
              onChange={(v: string) => { setReason(v); setErrors((p) => ({ ...p, reason: undefined })); }}
              options={Object.entries(status.reasons).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          {!confirming ? (
            <Button danger htmlType="submit">Review offboarding</Button>
          ) : (
            <div role="group" aria-label="Confirm offboarding">
              <Alert type="error" showIcon style={{ marginBottom: 12 }} title={<>
                End this person's employment on <strong>{leaveDate}</strong> ({reasonLabel(reason)})? Their department,
                title and salary end on that date and their portal access closes. This cannot be undone in the portal.
              </>} />
              <Space>
                <Button danger type="primary" onClick={confirm} loading={submitting}>{submitting ? "Saving…" : "Confirm offboarding"}</Button>
                <Button onClick={() => setConfirming(false)} disabled={submitting}>Back</Button>
              </Space>
            </div>
          )}
        </Form>
      )}
    </Card>
  );
}
