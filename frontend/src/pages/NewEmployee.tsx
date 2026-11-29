import { FormEvent, ReactNode, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Alert, Button, Card, DatePicker, Form, Input, InputNumber, Result, Select, Space } from "antd";
import { api, ApiError, CreatedEmployee, Department } from "../api";
import { fromDay, localIsoDate, toDay } from "../dates";

// Same limits as the API (backend/app/routers/hr_admin.py). They are repeated here only to give instant feedback;
// the API checks everything again and is the one that decides.
const MAX_FIRST = 14;
const MAX_LAST = 16;
const MIN_AGE = 16;
const MAX_SALARY = 1_000_000;
const EARLIEST_BIRTH = "1900-01-01";

interface FormState {
  first_name: string; last_name: string; gender: string; birth_date: string;
  hire_date: string; dept_no: string; title: string; salary: string;
}
type Errors = Partial<Record<keyof FormState, string>>;
const FIELDS: (keyof FormState)[] = ["first_name", "last_name", "gender", "birth_date", "hire_date", "dept_no", "title", "salary"];

const emptyForm = (): FormState => ({
  first_name: "", last_name: "", gender: "", birth_date: "", hire_date: localIsoDate(), dept_no: "", title: "", salary: "",
});

function ageOn(day: string, born: string): number {
  const [y, m, d] = day.split("-").map(Number);
  const [by, bm, bd] = born.split("-").map(Number);
  return y - by - (m < bm || (m === bm && d < bd) ? 1 : 0);
}

function validate(f: FormState): Errors {
  const e: Errors = {};
  if (!f.first_name.trim()) e.first_name = "Required";
  if (!f.last_name.trim()) e.last_name = "Required";
  if (!f.gender) e.gender = "Required";
  if (!f.birth_date) e.birth_date = "Required";
  else if (f.birth_date < EARLIEST_BIRTH || f.birth_date > localIsoDate()) e.birth_date = `Must be between ${EARLIEST_BIRTH} and today`;
  if (!f.hire_date) e.hire_date = "Required";
  else if (f.hire_date > localIsoDate(366)) e.hire_date = "Cannot be more than a year in the future";
  else if (f.birth_date && !e.birth_date && ageOn(f.hire_date, f.birth_date) < MIN_AGE) e.hire_date = `Employee must be at least ${MIN_AGE} on the hire date`;
  if (!f.dept_no) e.dept_no = "Required";
  if (!f.title) e.title = "Required";
  const salary = Number(f.salary);
  if (!f.salary.trim()) e.salary = "Required";
  else if (!Number.isInteger(salary) || salary < 1 || salary > MAX_SALARY) e.salary = `Whole dollars, 1 to ${MAX_SALARY.toLocaleString()}`;
  return e;
}

/** One labelled field: antd's error styling and message, or a hint when there is no error. */
function Field({ id, label, error, hint, children }: { id: string; label: string; error?: string; hint?: string; children: ReactNode }) {
  return (
    <Form.Item label={label} htmlFor={id} required validateStatus={error ? "error" : undefined}
      help={error ? <span id={`${id}-error`} role="alert">{error}</span> : undefined} extra={error ? undefined : hint}>
      {children}
    </Form.Item>
  );
}

/** A random Idempotency-Key (randomUUID needs HTTPS or localhost; fall back to random bytes elsewhere). */
function newHireKey(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

export default function NewEmployee() {
  const navigate = useNavigate();
  const [form, setForm] = useState<FormState>(emptyForm);
  const [errors, setErrors] = useState<Errors>({});
  const [banner, setBanner] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [created, setCreated] = useState<CreatedEmployee | null>(null);
  // One key per new hire, kept across retries and double clicks so the API hires once; a new one for "Add another".
  const [hireKey, setHireKey] = useState(newHireKey);
  const [depts, setDepts] = useState<Department[]>([]);
  const [titles, setTitles] = useState<string[]>([]);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    Promise.all([api.departments(), api.hireTitles()])
      .then(([d, t]) => { setDepts(d); setTitles(t); })
      .catch((e) => setLoadError(`Could not load the department and title lists: ${String(e)}`));
  }, []);

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((previous) => ({ ...previous, [key]: value }));
    setErrors((previous) => ({ ...previous, [key]: undefined }));   // clear a field's error as soon as it is edited
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting) return;
    const problems = validate(form);
    setErrors(problems);
    setBanner("");
    if (Object.keys(problems).length) { setBanner("Please correct the highlighted fields."); return; }
    setSubmitting(true);
    try {
      setCreated(await api.createEmployee({
        first_name: form.first_name.trim(), last_name: form.last_name.trim(), gender: form.gender as "M" | "F",
        birth_date: form.birth_date, hire_date: form.hire_date, dept_no: form.dept_no, title: form.title,
        salary: Number(form.salary),
      }, hireKey));
    } catch (e) {
      if (e instanceof ApiError) {
        const known: Errors = {};
        const other: string[] = [];
        for (const [field, message] of Object.entries(e.fieldErrors)) {
          if ((FIELDS as string[]).includes(field)) known[field as keyof FormState] = message;
          else other.push(`${field}: ${message}`);
        }
        setErrors(known);
        setBanner(e.status === 403 ? "You do not have permission to create employees."
          : [Object.keys(known).length ? "Please correct the highlighted fields." : e.message, ...other].join(" "));
      } else {
        setBanner(`Could not reach the server: ${String(e)}`);
      }
    } finally {
      setSubmitting(false);
    }
  }

  if (created) {
    return (
      <Result
        status="success"
        title="Employee created"
        subTitle={<span role="status">
          {created.first_name} {created.last_name} is employee #{created.emp_no}, {created.title} in {created.dept_name},
          starting {created.hire_date}.
        </span>}
        extra={[
          <Button key="view" type="primary" onClick={() => navigate(`/employees/${created.emp_no}`)}>View employee</Button>,
          <Button key="again" onClick={() => { setCreated(null); setForm(emptyForm()); setErrors({}); setBanner(""); setHireKey(newHireKey()); }}>
            Add another
          </Button>,
        ]}
      />
    );
  }

  const invalid = (key: keyof FormState) => ({
    id: key, disabled: submitting, status: errors[key] ? ("error" as const) : undefined,
    "aria-invalid": errors[key] ? true : undefined, "aria-describedby": errors[key] ? `${key}-error` : undefined,
  });

  return (
    <section style={{ maxWidth: 560 }}>
      <h2>New employee</h2>
      <Space orientation="vertical" size="middle" style={{ display: "flex" }}>
        {loadError && <Alert type="error" showIcon title={loadError} />}
        {banner && <Alert type="error" showIcon title={banner} />}
        <Form layout="vertical" component="form" onSubmitCapture={submit} noValidate>
          <Card title="Personal details" size="small" style={{ marginBottom: 16 }}>
            <Field id="first_name" label="First name" error={errors.first_name} hint={`Up to ${MAX_FIRST} characters`}>
              <Input {...invalid("first_name")} value={form.first_name} maxLength={MAX_FIRST} autoComplete="off"
                onChange={(e) => set("first_name", e.target.value)} />
            </Field>
            <Field id="last_name" label="Last name" error={errors.last_name} hint={`Up to ${MAX_LAST} characters`}>
              <Input {...invalid("last_name")} value={form.last_name} maxLength={MAX_LAST} autoComplete="off"
                onChange={(e) => set("last_name", e.target.value)} />
            </Field>
            <Field id="gender" label="Gender" error={errors.gender}>
              <Select {...invalid("gender")} value={form.gender || undefined} placeholder="Select…"
                onChange={(value: string) => set("gender", value)}
                options={[{ value: "F", label: "Female" }, { value: "M", label: "Male" }]} />
            </Field>
            <Field id="birth_date" label="Date of birth" error={errors.birth_date}>
              <DatePicker {...invalid("birth_date")} value={toDay(form.birth_date)} style={{ width: "100%" }}
                disabledDate={(d) => { const v = d.format("YYYY-MM-DD"); return v < EARLIEST_BIRTH || v > localIsoDate(); }}
                onChange={(d) => set("birth_date", fromDay(d))} />
            </Field>
          </Card>
          <Card title="Job details" size="small" style={{ marginBottom: 16 }}>
            <Field id="hire_date" label="Hire date" error={errors.hire_date} hint="Also the start date of the department, title and salary">
              <DatePicker {...invalid("hire_date")} value={toDay(form.hire_date)} style={{ width: "100%" }}
                disabledDate={(d) => d.format("YYYY-MM-DD") > localIsoDate(366)}
                onChange={(d) => set("hire_date", fromDay(d))} />
            </Field>
            <Field id="dept_no" label="Department" error={errors.dept_no}>
              <Select {...invalid("dept_no")} value={form.dept_no || undefined} placeholder="Select…"
                onChange={(value: string) => set("dept_no", value)}
                options={depts.map((d) => ({ value: d.dept_no, label: d.dept_name }))} />
            </Field>
            <Field id="title" label="Job title" error={errors.title}>
              <Select {...invalid("title")} value={form.title || undefined} placeholder="Select…"
                onChange={(value: string) => set("title", value)}
                options={titles.map((t) => ({ value: t, label: t }))} />
            </Field>
            <Field id="salary" label="Starting salary (USD per year)" error={errors.salary}>
              <InputNumber {...invalid("salary")} value={form.salary === "" ? null : Number(form.salary)}
                prefix="$" min={1} max={MAX_SALARY} step={1000} style={{ width: "100%" }}
                onChange={(value) => set("salary", value == null ? "" : String(value))} />
            </Field>
          </Card>
          <Space>
            <Button type="primary" htmlType="submit" loading={submitting} disabled={!!loadError}>
              {submitting ? "Creating…" : "Create employee"}
            </Button>
            <Link to="/">Cancel</Link>
          </Space>
        </Form>
      </Space>
    </section>
  );
}
