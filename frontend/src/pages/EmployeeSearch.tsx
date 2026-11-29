import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, Department, EmployeeRow, EmployeeSortColumn, SortDirection } from "../api";
import { Alert, Checkbox, DatePicker, Flex, Form, Input, Select, Table, TableProps, Typography } from "antd";
import { fromDay, toDay } from "../dates";


const PAGE_SIZE = 25;

export default function EmployeeSearch() {
  const [q, setQ] = useState("");
  const [dept, setDept] = useState("");
  const [title, setTitle] = useState("");
  const [searchText, setSearchText] = useState({ q: "", title: "" });
  const [hiredFrom, setHiredFrom] = useState("");
  const [hiredTo, setHiredTo] = useState("");
  const [includeFormer, setIncludeFormer] = useState(false);
  const [page, setPage] = useState(1);
  const [depts, setDepts] = useState<Department[]>([]);
  const [rows, setRows] = useState<EmployeeRow[]>([]);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState("");
  const [sort, setSort] = useState<{ column: EmployeeSortColumn; direction: SortDirection }>({ column: "name", direction: "asc" });
  const [loading, setLoading] = useState(true);
  const invalidDateRange = Boolean(hiredFrom && hiredTo && hiredFrom > hiredTo);
  const debouncing = q !== searchText.q || title !== searchText.title;
  const busy = loading || debouncing;

  
  useEffect(() => { api.departments().then(setDepts).catch((e) => setError(String(e))); }, []);
  useEffect(() => {
    if (!debouncing) return;
    const t = setTimeout(() => {
      setSearchText({ q, title });
      // Reset together with the new text so we don't fetch page 1 with the old search.
      setPage(1);
    }, 250);
    return () => clearTimeout(t);
  }, [q, title, debouncing]);

  useEffect(() => {
    if (invalidDateRange) {
      setRows([]);
      setTotal(0);
      setError("");
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    api.searchEmployees({ q: searchText.q.length >= 2 ? searchText.q : "", dept, title: searchText.title,
      hiredFrom, hiredTo, includeFormer, page, sortBy: sort.column, sortDir: sort.direction })
      .then((r) => { if (active) { setRows(r.items); setTotal(r.total); setError(""); } })
      .catch((e) => { if (active) setError(String(e)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [searchText, dept, hiredFrom, hiredTo, includeFormer, page, sort, invalidDateRange]);

  const sortOrderFor = (col: EmployeeSortColumn) =>
    sort.column === col ? (sort.direction === "asc" ? "ascend" : "descend") : null;

  const tableColumns: TableProps<EmployeeRow>["columns"] = [
    {
      title: "Name",
      key: "name",
      sorter: true,
      sortOrder: sortOrderFor("name"),
      sortDirections: ["ascend", "descend"],
      render: (_, r) => (
        <Link to={`/employees/${r.emp_no}`}>{r.last_name} {r.first_name}</Link>
      ),
    },
    {
      title: "Title",
      dataIndex: "title",
      key: "title",
      sorter: true,
      sortOrder: sortOrderFor("title"),
      sortDirections: ["ascend", "descend"],
    },
    {
      title: "Department",
      dataIndex: "dept_name",
      key: "department",
      sorter: true,
      sortOrder: sortOrderFor("department"),
      sortDirections: ["ascend", "descend"],
    },
    {
      title: "Hired Date",
      dataIndex: "hire_date",
      key: "hire_date",
      sorter: true,
      sortOrder: sortOrderFor("hire_date"),
      sortDirections: ["ascend", "descend"],
      render: (v: string) => new Date(v).toLocaleDateString(),
    },
  ];

  const handleTableChange: TableProps<EmployeeRow>["onChange"] = (pager, _filters, sorter) => {
    const s = Array.isArray(sorter) ? sorter[0] : sorter;
    const column = (s?.order ? s.columnKey : "name") as EmployeeSortColumn;
    const direction: SortDirection = s?.order === "descend" ? "desc" : "asc";

    if (column !== sort.column || direction !== sort.direction) {
      setSort({ column, direction });
      setPage(1); // new sort order: start from the first page
    } else {
      setPage(pager.current ?? 1);
    }
  };


  return (
    <section>
    
      <h2>Employee directory</h2>
      <Form layout="vertical" component="div">
        <Flex wrap gap={12} align="end">
          <Form.Item label="Name" htmlFor="search-name" style={{ marginBottom: 0 }}>
            <Input id="search-name" placeholder="Search by name…" allowClear value={q}
              onChange={(e) => setQ(e.target.value)} style={{ width: 160 }} />
          </Form.Item>
          <Form.Item label="Department" htmlFor="search-dept" style={{ marginBottom: 0 }}>
            <Select id="search-dept" value={dept} style={{ width: 160 }}
              onChange={(value) => { setDept(value); setPage(1); }}
              options={[{ value: "", label: "All departments" },
                ...depts.map((d) => ({ value: d.dept_no, label: d.dept_name }))]} />
          </Form.Item>
          <Form.Item label="Title" htmlFor="search-title" style={{ marginBottom: 0 }}>
            <Input id="search-title" placeholder="Search by title…" allowClear value={title}
              onChange={(e) => setTitle(e.target.value)} style={{ width: 160 }} />
          </Form.Item>
          <Form.Item label="Hired from" htmlFor="hired-from" style={{ marginBottom: 0 }}>
            <DatePicker id="hired-from" value={toDay(hiredFrom)} status={invalidDateRange ? "error" : undefined}
              disabledDate={(d) => Boolean(hiredTo) && d.format("YYYY-MM-DD") > hiredTo}
              aria-invalid={invalidDateRange} aria-describedby="hire-date-help"
              onChange={(d) => { setHiredFrom(fromDay(d)); setPage(1); }} />
          </Form.Item>
          <Form.Item label="Hired to" htmlFor="hired-to" style={{ marginBottom: 0 }}>
            <DatePicker id="hired-to" value={toDay(hiredTo)} status={invalidDateRange ? "error" : undefined}
              disabledDate={(d) => Boolean(hiredFrom) && d.format("YYYY-MM-DD") < hiredFrom}
              aria-invalid={invalidDateRange} aria-describedby="hire-date-help"
              onChange={(d) => { setHiredTo(fromDay(d)); setPage(1); }} />
          </Form.Item>
          <Form.Item style={{ marginBottom: 0 }}>
            <Checkbox checked={includeFormer} onChange={(e) => { setIncludeFormer(e.target.checked); setPage(1); }}>
              Include former employees
            </Checkbox>
          </Form.Item>
        </Flex>
      </Form>

      <Typography.Paragraph id="hire-date-help" role={invalidDateRange ? "alert" : undefined}
        type={invalidDateRange ? "danger" : "secondary"} style={{ marginTop: 8 }}>
        {invalidDateRange ? "Hired from must be on or before Hired to." : "Hire dates include both endpoints. Leave either date blank for no limit."}
      </Typography.Paragraph>
      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 12 }} />}
      
      
      <Table<EmployeeRow>
        columns={tableColumns}
        dataSource={rows}
        rowKey="emp_no"
        loading={busy}
        onChange={handleTableChange}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total,
          showSizeChanger: false,
          showTotal: (t) => `Total ${t.toLocaleString()} results`,
        }}
      />
      
    </section>

  );
}
