"""Dashboard figures, each computed in Postgres in one query: the HR dashboard (whole company: headcount, salaries,
hiring and gender pay) and the manager team dashboard (one department the manager currently manages).

"Current" means in effect today (from_date <= today < to_date), not merely "ends 9999-01-01": a future-dated salary
change or a hire with a future start date only counts once it takes effect. The query runs as the caller, so row-level
security still applies to salaries (the route is HR-only, and HR admins may read every salary).

The result is cached for a minute per API process, because the query reads every salary row. Hiring and salary
changes clear it after they commit, so HR sees its own changes at once.

Medians and quartiles are cast to numeric before rounding: Postgres rounds double precision half-to-even (80742.5 ->
80742) but numeric half-up (80742.5 -> 80743, as the average already is), and every figure should round the same way."""
from threading import Lock
from time import monotonic

DASHBOARD_SQL = """
WITH cur AS MATERIALIZED (
  SELECT e.emp_no, e.gender::text AS gender, de.dept_no, s.salary, t.title
  FROM hr.dept_emp de
  JOIN hr.employees e ON e.emp_no = de.emp_no
  LEFT JOIN hr.salaries s ON s.emp_no = de.emp_no AND s.from_date <= CURRENT_DATE AND s.to_date > CURRENT_DATE
  LEFT JOIN hr.titles t ON t.emp_no = de.emp_no AND t.from_date <= CURRENT_DATE
                    AND COALESCE(t.to_date, DATE '9999-01-01') > CURRENT_DATE
  WHERE de.from_date <= CURRENT_DATE AND de.to_date > CURRENT_DATE
),
hires AS (
  SELECT extract(year FROM hire_date)::int AS year, count(*) AS hires FROM hr.employees GROUP BY 1
)
SELECT json_build_object(
  'as_of', CURRENT_DATE,
  'headcount', (SELECT count(*) FROM cur),
  'departments', (SELECT count(*) FROM hr.departments),
  'salary', (SELECT json_build_object(
      'count', count(salary),
      'median', round((percentile_cont(0.5) WITHIN GROUP (ORDER BY salary))::numeric),
      'p25', round((percentile_cont(0.25) WITHIN GROUP (ORDER BY salary))::numeric),
      'p75', round((percentile_cont(0.75) WITHIN GROUP (ORDER BY salary))::numeric),
      'mean', round(avg(salary))) FROM cur),
  'gender', (SELECT json_build_object(
      'female', count(*) FILTER (WHERE gender = 'F'),
      'male', count(*) FILTER (WHERE gender = 'M'),
      'female_median', round((percentile_cont(0.5) WITHIN GROUP (ORDER BY salary) FILTER (WHERE gender = 'F'))::numeric),
      'male_median', round((percentile_cont(0.5) WITHIN GROUP (ORDER BY salary) FILTER (WHERE gender = 'M'))::numeric)) FROM cur),
  'by_department', COALESCE((SELECT json_agg(x ORDER BY x.headcount DESC, x.dept_name) FROM (
      SELECT d.dept_no, d.dept_name, count(c.emp_no) AS headcount,
             round((percentile_cont(0.5) WITHIN GROUP (ORDER BY c.salary))::numeric) AS median_salary,
             round((percentile_cont(0.25) WITHIN GROUP (ORDER BY c.salary))::numeric) AS p25,
             round((percentile_cont(0.75) WITHIN GROUP (ORDER BY c.salary))::numeric) AS p75,
             count(*) FILTER (WHERE c.gender = 'F') AS female,
             count(*) FILTER (WHERE c.gender = 'M') AS male,
             round((percentile_cont(0.5) WITHIN GROUP (ORDER BY c.salary) FILTER (WHERE c.gender = 'F'))::numeric) AS female_median,
             round((percentile_cont(0.5) WITHIN GROUP (ORDER BY c.salary) FILTER (WHERE c.gender = 'M'))::numeric) AS male_median
      FROM hr.departments d LEFT JOIN cur c ON c.dept_no = d.dept_no
      GROUP BY d.dept_no, d.dept_name) x), '[]'::json),
  'by_title', COALESCE((SELECT json_agg(x ORDER BY x.median_salary DESC NULLS LAST, x.title) FROM (
      SELECT title, count(*) AS headcount,
             round((percentile_cont(0.5) WITHIN GROUP (ORDER BY salary))::numeric) AS median_salary,
             round((percentile_cont(0.25) WITHIN GROUP (ORDER BY salary))::numeric) AS p25,
             round((percentile_cont(0.75) WITHIN GROUP (ORDER BY salary))::numeric) AS p75
      FROM cur WHERE title IS NOT NULL GROUP BY title) x), '[]'::json),
  -- Every year from the first hire to the last, including years with no hires (an honest time axis).
  'hires_by_year', COALESCE((SELECT json_agg(json_build_object('year', y, 'hires', COALESCE(h.hires, 0)) ORDER BY y)
      FROM generate_series((SELECT min(year) FROM hires), (SELECT max(year) FROM hires)) y
      LEFT JOIN hires h ON h.year = y), '[]'::json)
) AS data
"""


TEAM_SQL = """
WITH team AS MATERIALIZED (
  SELECT e.emp_no, e.first_name, e.last_name, e.hire_date, s.salary, t.title
  FROM hr.dept_emp de
  JOIN hr.employees e ON e.emp_no = de.emp_no
  LEFT JOIN hr.salaries s ON s.emp_no = de.emp_no AND s.from_date <= CURRENT_DATE AND s.to_date > CURRENT_DATE
  LEFT JOIN hr.titles t ON t.emp_no = de.emp_no AND t.from_date <= CURRENT_DATE
                    AND COALESCE(t.to_date, DATE '9999-01-01') > CURRENT_DATE
  WHERE de.dept_no = %(dept)s AND de.from_date <= CURRENT_DATE AND de.to_date > CURRENT_DATE
),
bands AS (   -- $10,000 salary bands, every band from the lowest to the highest (an honest axis)
  SELECT (salary / 10000) * 10000 AS band, count(*) AS headcount FROM team WHERE salary IS NOT NULL GROUP BY 1
),
hires AS (
  SELECT extract(year FROM hire_date)::int AS year, count(*) AS hires FROM team GROUP BY 1
)
SELECT json_build_object(
  'as_of', CURRENT_DATE,
  'headcount', (SELECT count(*) FROM team),
  'salary', (SELECT json_build_object(
      'count', count(salary),
      'median', round((percentile_cont(0.5) WITHIN GROUP (ORDER BY salary))::numeric),
      'p25', round((percentile_cont(0.25) WITHIN GROUP (ORDER BY salary))::numeric),
      'p75', round((percentile_cont(0.75) WITHIN GROUP (ORDER BY salary))::numeric)) FROM team),
  'salary_bands', COALESCE((SELECT json_agg(json_build_object('band_from', b, 'band_to', b + 10000,
                                                              'headcount', COALESCE(bands.headcount, 0)) ORDER BY b)
      FROM generate_series((SELECT min(band) FROM bands), (SELECT max(band) FROM bands), 10000) b
      LEFT JOIN bands ON bands.band = b), '[]'::json),
  'by_title', COALESCE((SELECT json_agg(x ORDER BY x.median_salary DESC NULLS LAST, x.title) FROM (
      SELECT title, count(*) AS headcount,
             round((percentile_cont(0.5) WITHIN GROUP (ORDER BY salary))::numeric) AS median_salary
      FROM team WHERE title IS NOT NULL GROUP BY title) x), '[]'::json),
  'hires_by_year', COALESCE((SELECT json_agg(json_build_object('year', y, 'hires', COALESCE(h.hires, 0)) ORDER BY y)
      FROM generate_series((SELECT min(year) FROM hires), (SELECT max(year) FROM hires)) y
      LEFT JOIN hires h ON h.year = y), '[]'::json),
  -- Salary changes HR has scheduled that have not started yet (at most one per person).
  'pending_changes', COALESCE((SELECT json_agg(json_build_object(
        'emp_no', t.emp_no, 'first_name', t.first_name, 'last_name', t.last_name,
        'current_salary', t.salary, 'new_salary', s.salary, 'effective_date', s.from_date) ORDER BY s.from_date, t.last_name)
      FROM team t JOIN hr.salaries s ON s.emp_no = t.emp_no AND s.from_date > CURRENT_DATE), '[]'::json),
  'newest', COALESCE((SELECT json_agg(x) FROM (
      SELECT emp_no, first_name, last_name, title, hire_date FROM team
      ORDER BY hire_date DESC, emp_no DESC LIMIT 5) x), '[]'::json)
) AS data
"""


class DashboardCache:
    """Cached results per API process, by key (the HR dashboard uses the default key; the team dashboard one key per
    manager and department), with a size limit. A generation counter means a query that started before a hire or
    salary change committed cannot store its now-stale result afterwards; invalidate() clears every key."""

    def __init__(self, ttl: float = 60, max_entries: int = 256):
        self.ttl = ttl
        self.max_entries = max_entries
        self._entries: dict[object, tuple[float, dict]] = {}
        self._generation = 0
        self._lock = Lock()

    def get(self, key: object = None) -> tuple[dict | None, int]:
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and monotonic() < entry[0]:
                return entry[1], self._generation
            self._entries.pop(key, None)
            return None, self._generation

    def put(self, value: dict, generation: int, key: object = None) -> None:
        with self._lock:
            if generation != self._generation:
                return
            if key not in self._entries and len(self._entries) >= self.max_entries:
                self._entries.pop(next(iter(self._entries)))   # drop the oldest entry
            self._entries[key] = (monotonic() + self.ttl, value)

    def invalidate(self) -> None:
        with self._lock:
            self._generation += 1
            self._entries.clear()


dashboard_cache = DashboardCache()
