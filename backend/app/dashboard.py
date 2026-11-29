"""HR dashboard figures: headcount, salaries, hiring and gender pay, computed in Postgres in one query.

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


class DashboardCache:
    """One cached result per API process, with a generation counter so a query that started before a hire or salary
    change committed cannot store its now-stale result afterwards."""

    def __init__(self, ttl: float = 60):
        self.ttl = ttl
        self._value: dict | None = None
        self._expires = 0.0
        self._generation = 0
        self._lock = Lock()

    def get(self) -> tuple[dict | None, int]:
        with self._lock:
            if self._value is not None and monotonic() < self._expires:
                return self._value, self._generation
            self._value = None
            return None, self._generation

    def put(self, value: dict, generation: int) -> None:
        with self._lock:
            if generation == self._generation:
                self._value, self._expires = value, monotonic() + self.ttl

    def invalidate(self) -> None:
        with self._lock:
            self._generation += 1
            self._value = None


dashboard_cache = DashboardCache()
