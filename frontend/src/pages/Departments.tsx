import { useEffect, useState } from "react";
import { api, Department } from "../api";
import { Alert, Table, TableProps } from "antd";

export default function Departments() {
  const [depts, setDepts] = useState<Department[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    api.departments().then(setDepts)
      .catch((e) => { setDepts([]); setError(`Could not load departments: ${String(e)}`); })
      .finally(() => setLoading(false));
  }, []);
  
  interface DataType {
    key: string;
    dept_name: string;
    dept_no: string;
    headcount: number;
  }
  
  const columns: TableProps<DataType>["columns"] = [
    {
      title: "Code",
      dataIndex: "dept_no",
      key: "dept_no"
    },
    {
      title: "Department",
      dataIndex: "dept_name",
      key: "dept_name"
    },
    {
      title: "Headcount",
      dataIndex: "headcount",
      key: "headcount",
      align: "right",
      render: (n: number) => n.toLocaleString(),
    }
  ];

  return (
    <section>
      <h2>Departments</h2>
      {/* <table width="100%">
        <thead><tr><th align="left">Code</th><th align="left">Name</th><th align="right">Headcount</th></tr></thead>
        <tbody>{depts.map((d) => (
          <tr key={d.dept_no}><td>{d.dept_no}</td><td>{d.dept_name}</td><td align="right">{d.headcount.toLocaleString()}</td></tr>
        ))}</tbody>
      </table> */}

      {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 12 }} />}
      <Table<DataType> columns={columns} loading={loading} pagination={false}
        dataSource={depts.map((d) => ({ ...d, key: d.dept_no }))} />

    </section>
  );
}
