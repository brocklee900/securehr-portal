import { useEffect, useState } from "react";
import { Alert, Flex, Input, Select, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { api, AuditRow } from "../api";

const ACTIONS = ["", "search", "read", "list", "create", "update", "denied"];   // update = salary changes
const PAGE_SIZE = 50;

const columns: ColumnsType<AuditRow> = [
  {
    title: "Time",
    dataIndex: "at",
    render: (v: string) => new Date(v).toLocaleString(),
    sorter: (a, b) => new Date(a.at).getTime() - new Date(b.at).getTime(),
  },
  {
    title: "User",
    dataIndex: "username",
    sorter: (a, b) => (a.username ?? "").localeCompare(b.username ?? ""),
  },
  {
    title: "Role",
    dataIndex: "role",
    sorter: (a, b) => (a.role ?? "").localeCompare(b.role ?? ""),
  },
  {
    title: "Action",
    dataIndex: "action",
    sorter: (a, b) => (a.action ?? "").localeCompare(b.action ?? ""),
  },
  {
    title: "Resource",
    dataIndex: "resource",
    sorter: (a, b) => (a.resource ?? "").localeCompare(b.resource ?? ""),
  },
  {
    title: "Detail",
    dataIndex: "detail",
    render: (v: unknown) => <code>{JSON.stringify(v)}</code>,
  },
];

export default function Audit() {
  const [username, setUsername] = useState("");
  const [action, setAction] = useState("");
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => {
      setLoading(true);
      api.audit(username.trim(), action, page)
        .then((r) => { setRows(r.items); setTotal(r.total); setError(""); })
        .catch((e) => setError(String(e)))
        .finally(() => setLoading(false));
    }, 250);
    return () => clearTimeout(t);
  }, [username, action, page]);

  return (
    <section>
      <h2>Audit log</h2>
      <Flex wrap gap={12}>
        <Input aria-label="Filter by username" placeholder="Filter by username…" allowClear value={username}
          style={{ width: 220 }} onChange={(e) => { setUsername(e.target.value); setPage(1); }} />
        <Select aria-label="Filter by action" value={action} style={{ width: 160 }}
          onChange={(value) => { setAction(value); setPage(1); }}
          options={ACTIONS.map((a) => ({ value: a, label: a || "All actions" }))} />
      </Flex>
      {error && <Alert type="error" showIcon title={error} style={{ marginTop: 12 }} />}
      <Table<AuditRow>
        style={{ marginTop: 12 }}
        size="small"
        rowKey="id"
        columns={columns}
        dataSource={rows}
        loading={loading}
        scroll={{ x: "max-content" }}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total,
          showSizeChanger: false,
          showTotal: (t) => `${t.toLocaleString()} ${t === 1 ? "entry" : "entries"}`,
          onChange: (p) => setPage(p),
        }}
      />
    </section>
  );
}