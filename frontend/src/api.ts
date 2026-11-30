import { keycloak } from "./auth";

export interface EmployeeRow {
  emp_no: number; first_name: string; last_name: string; hire_date: string;
  dept_no: string | null; dept_name: string | null; title: string | null;
}
export type EmployeeSortColumn = "name" | "title" | "department" | "hire_date";
export type SortDirection = "asc" | "desc";
export interface EmployeeSearchParams {
  q: string; dept: string; title: string; hiredFrom: string; hiredTo: string; includeFormer?: boolean;
  page: number; sortBy: EmployeeSortColumn; sortDir: SortDirection;
}
export interface Page<T> { items: T[]; total: number; page: number; page_size: number }
export interface Department { dept_no: string; dept_name: string; headcount: number }
export interface Salary { salary: number; from_date: string; to_date: string }
export interface AuditRow {
  id: number; at: string; username: string; role: string;
  action: string; resource: string; detail: Record<string, unknown>;
}
export type SearchSloPeriod = "1h" | "24h" | "7d" | "30d";
export interface SearchSloMeasurements {
  total: number | null; good: number | null; bad: number | null; server_errors: number | null; slow: number | null;
  good_ratio: number | null; error_budget_remaining_ratio: number | null;
  status: "met" | "below_target" | "no_traffic" | "unknown";
}
export interface SearchSloPoint extends SearchSloMeasurements { at: string }
export interface SearchSloHistory {
  period: SearchSloPeriod; start: string; end: string; step_seconds: number; target: number;
  summary: SearchSloMeasurements; points: SearchSloPoint[];
}
export interface Title { title: string; from_date: string; to_date: string }
export interface NewEmployee {
  first_name: string; last_name: string; gender: "M" | "F"; birth_date: string; hire_date: string;
  dept_no: string; title: string; salary: number;
}
export interface CreatedEmployee extends NewEmployee { emp_no: number; dept_name: string }
/** GET /hr/employees/{n}/salary-change: everything the salary-change form needs. */
export interface SalaryChangeStatus {
  can_change: boolean; reason: string | null;
  current: Salary | null;   // the salary in effect today
  pending: Salary | null;   // a change that starts later (at most one)
  earliest_date: string; latest_date: string;
}
export interface SalaryChanged extends Salary { emp_no: number; previous: Salary }
/** GET /hr/employees/{n}/title-change: everything the title-change form needs. */
export interface TitleChangeStatus {
  can_change: boolean; reason: string | null;
  current: Title | null;   // the title in effect today
  pending: Title | null;   // a change that starts later (at most one)
  titles: string[];        // titles that can be given (excludes the current one)
  earliest_date: string; latest_date: string;
}
/** GET /hr/employees/{n}/offboarding: a recorded departure (with the IT checklist), or whether one can be recorded. */
export interface OffboardingStatus {
  can_offboard: boolean; reason: string | null;
  departure: { leave_date: string; reason: string; recorded_by: string; recorded_at: string } | null;
  checklist: string[] | null;
  reasons: Record<string, string>;   // reason key -> label
  earliest_date?: string; latest_date?: string;
}
/** GET /hr/employees/{n}/transfer: everything the transfer form needs. */
export interface DeptMembership { dept_no: string; dept_name: string; from_date: string; to_date: string }
export interface TransferStatus {
  can_change: boolean; reason: string | null;
  current: DeptMembership | null;   // the department in effect today
  pending: DeptMembership | null;   // a transfer that starts later (at most one)
  departments: { dept_no: string; dept_name: string }[];   // where they can go (excludes the current one)
  earliest_date: string; latest_date: string;
}
export interface Transferred extends DeptMembership { emp_no: number; previous: DeptMembership }
export interface TitleChanged extends Title {
  emp_no: number; previous: Title; salary?: { salary: number; previous: number };
}
/** GET /me/profile: the signed-in person's own record (404 when the sign-in has no linked employee). */
export interface Profile {
  emp_no: number; first_name: string; last_name: string; gender: string; birth_date: string; hire_date: string;
  as_of: string; dept_no: string | null; dept_name: string | null; title: string | null;
  salary: Salary | null; pending_salary: Salary | null;
  salaries: Salary[]; titles: Title[];
  departments: { dept_no: string; dept_name: string; from_date: string; to_date: string }[];
  manages: { dept_no: string; dept_name: string }[];
}
/** GET /manager/dashboard. `departments` is empty when the caller manages no department today (then nothing else is sent). */
export interface TeamDashboard {
  departments: { dept_no: string; dept_name: string }[];
  dept_no?: string; dept_name?: string; as_of?: string; headcount?: number;
  salary?: { count: number; median: number | null; p25: number | null; p75: number | null };
  salary_bands?: { band_from: number; band_to: number; headcount: number }[];
  by_title?: { title: string; headcount: number; median_salary: number | null }[];
  hires_by_year?: { year: number; hires: number }[];
  pending_changes?: { emp_no: number; first_name: string; last_name: string; current_salary: number | null; new_salary: number; effective_date: string }[];
  newest?: { emp_no: number; first_name: string; last_name: string; title: string | null; hire_date: string }[];
}
/** GET /hr/dashboard. "Current" means in effect today. Medians and quartiles are null when there is no salary data. */
export interface DashboardDept {
  dept_no: string; dept_name: string; headcount: number;
  median_salary: number | null; p25: number | null; p75: number | null;
  female: number; male: number; female_median: number | null; male_median: number | null;
}
export interface DashboardTitle { title: string; headcount: number; median_salary: number | null; p25: number | null; p75: number | null }
export interface Dashboard {
  as_of: string; headcount: number; departments: number;
  salary: { count: number; median: number | null; p25: number | null; p75: number | null; mean: number | null };
  gender: { female: number; male: number; female_median: number | null; male_median: number | null };
  by_department: DashboardDept[]; by_title: DashboardTitle[]; hires_by_year: { year: number; hires: number }[];
}

/** A failed request. `fieldErrors` maps a form field to the API's message when the API says which field was wrong. */
export class ApiError extends Error {
  constructor(public status: number, message: string, public fieldErrors: Record<string, string> = {}) {
    super(message);
  }
}

async function get<T>(path: string): Promise<T> {
  await keycloak.updateToken(30);
  const res = await fetch(`/api${path}`, { headers: { Authorization: `Bearer ${keycloak.token}` } });
  if (!res.ok) throw await apiError(res);
  return res.json() as Promise<T>;
}

async function post<T>(path: string, body: unknown, extraHeaders: Record<string, string> = {}): Promise<T> {
  await keycloak.updateToken(30);
  const res = await fetch(`/api${path}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${keycloak.token}`, "Content-Type": "application/json", ...extraHeaders },
    body: JSON.stringify(body),
  });
  if (res.ok) return res.json() as Promise<T>;
  throw await apiError(res);
}

/** Turns a failed response into an ApiError, using the API's own message when it sent one. */
async function apiError(res: Response): Promise<ApiError> {
  let detail: unknown;
  try { detail = (await res.json()).detail; } catch { /* the error body was not JSON */ }
  const fieldErrors: Record<string, string> = {};
  let message = `${res.status} ${res.statusText}`;
  if (typeof detail === "string") {
    message = detail;
  } else if (Array.isArray(detail)) {   // FastAPI validation errors: [{ loc: ["body", "salary"], msg: "..." }]
    for (const item of detail as { loc?: unknown[]; msg?: unknown }[]) {
      const field = item.loc?.[item.loc.length - 1];
      if (typeof field === "string" && typeof item.msg === "string" && !(field in fieldErrors)) {
        fieldErrors[field] = item.msg.replace(/^Value error, /, "");
      }
    }
  }
  return new ApiError(res.status, message, fieldErrors);
}

export const api = {
  searchEmployees: ({ q, dept, title, hiredFrom, hiredTo, includeFormer, page, sortBy, sortDir }: EmployeeSearchParams) => {
    const params = new URLSearchParams({ page: String(page), page_size: "25", sort_by: sortBy, sort_dir: sortDir });
    if (q) params.set("q", q);
    if (dept) params.set("dept_no", dept);
    if (title) params.set("title", title);
    if (hiredFrom) params.set("hired_from", hiredFrom);
    if (hiredTo) params.set("hired_to", hiredTo);
    if (includeFormer) params.set("include_former", "true");
    return get<Page<EmployeeRow>>(`/employees?${params}`);
  },
  employee: (id: string) => get<EmployeeRow & { gender?: string; birth_date?: string }>(`/employees/${id}`),
  titles: (id: string) => get<Title[]>(`/employees/${id}/titles`),
  salaries: (id: string) => get<Salary[]>(`/employees/${id}/salaries`),
  audit: (username: string, action: string, page: number) =>
    get<Page<AuditRow>>(`/audit?page=${page}&page_size=50${username ? `&username=${encodeURIComponent(username)}` : ""}${action ? `&action=${encodeURIComponent(action)}` : ""}`),
  departments: () => get<Department[]>("/departments"),
  hireTitles: () => get<string[]>("/hr/titles"),
  /** The same idempotencyKey for retries of one hire: the API creates the employee only once. */
  createEmployee: (employee: NewEmployee, idempotencyKey: string) =>
    post<CreatedEmployee>("/hr/employees", employee, { "Idempotency-Key": idempotencyKey }),
  dashboard: () => get<Dashboard>("/hr/dashboard"),
  searchSloHistory: (period: SearchSloPeriod, end?: string) =>
    get<SearchSloHistory>(`/monitoring/search-history?${new URLSearchParams({ period, ...(end ? { end } : {}) })}`),
  testDiscordAlert: () => post<{ status: string; message: string; cooldown_seconds: number }>("/monitoring/test-alert", {}),
  profile: () => get<Profile>("/me/profile"),
  teamDashboard: (deptNo?: string) => get<TeamDashboard>(`/manager/dashboard${deptNo ? `?dept_no=${encodeURIComponent(deptNo)}` : ""}`),
  salaryChangeStatus: (id: string) => get<SalaryChangeStatus>(`/hr/employees/${id}/salary-change`),
  me: () => get<{ username: string; role: string; emp_no: number | null }>("/me"),
  offboardingStatus: (id: string) => get<OffboardingStatus>(`/hr/employees/${id}/offboarding`),
  offboard: (id: string, leave_date: string, reason: string) =>
    post<{ emp_no: number; leave_date: string; reason: string; ended: string[]; checklist: string[] }>(
      `/hr/employees/${id}/offboarding`, { leave_date, reason }),
  transferStatus: (id: string) => get<TransferStatus>(`/hr/employees/${id}/transfer`),
  transfer: (id: string, dept_no: string, effective_date: string) =>
    post<Transferred>(`/hr/employees/${id}/departments`, { dept_no, effective_date }),
  titleChangeStatus: (id: string) => get<TitleChangeStatus>(`/hr/employees/${id}/title-change`),
  changeTitle: (id: string, title: string, effective_date: string, salary?: number) =>
    post<TitleChanged>(`/hr/employees/${id}/titles`, salary === undefined ? { title, effective_date } : { title, effective_date, salary }),
  changeSalary: (id: string, salary: number, effective_date: string) =>
    post<SalaryChanged>(`/hr/employees/${id}/salaries`, { salary, effective_date }),
  department: (no: string) => get<{ dept_no: string; dept_name: string; managers: { emp_no: number; first_name: string; last_name: string }[] }>(`/departments/${no}`),
};
