import { useEffect, useState } from "react";
import { Link, Route, Routes } from "react-router-dom";
import { api, ApiError } from "./api";
import { currentRole, keycloak } from "./auth";
import Audit from "./pages/Audit";
import Dashboard from "./pages/Dashboard";
import Profile from "./pages/Profile";
import Team from "./pages/Team";
import Departments from "./pages/Departments";
import EmployeeDetail from "./pages/EmployeeDetail";
import EmployeeSearch from "./pages/EmployeeSearch";
import NewEmployee from "./pages/NewEmployee";
import SearchSlo from "./pages/SearchSlo";
import { Breadcrumb, Button, Result } from 'antd';

const notAuthorized = <Result status="403" title="Not authorized" subTitle="Your role does not have access to this page." />;

export default function App() {
  const role = currentRole();
  // People whose employment has ended can still sign in to Keycloak until IT disables their account, but the API
  // refuses them; show one clear page instead of every page failing.
  const [closed, setClosed] = useState("");
  useEffect(() => {
    api.me().catch((e) => { if (e instanceof ApiError && e.status === 403) setClosed(e.message); });
  }, []);
  if (closed) {
    return <Result status="403" title="Access closed" subTitle={closed}
      extra={<Button onClick={() => keycloak.logout({ redirectUri: window.location.origin })}>Sign out</Button>} />;
  }
  
  // Router links (not href) so moving between pages does not reload the app and re-run the login.
  // HR-only pages are listed for HR admins only, as before the UI update.
  const breadItems = [
    { to: "/", label: "Employees" },
    { to: "/departments", label: "Departments" },
    { to: "/me", label: "My profile" },
    ...(role === "manager" ? [{ to: "/team", label: "My team" }] : []),
    ...(role === "hr_admin" ? [{ to: "/dashboard", label: "Dashboard" }, { to: "/employees/new", label: "New employee" },
      { to: "/audit", label: "Audit log" }, { to: "/monitoring", label: "Search SLO" }] : []),
  ].map(({ to, label }) => ({ title: <Link to={to}>{label}</Link> }));

  return (
    <div style={{ fontFamily: "system-ui, sans-serif", maxWidth: 960, margin: "0 auto", padding: 16 }}>
      <header style={{ display: "flex", flexWrap: "wrap", rowGap: 4, columnGap: 16, alignItems: "center", borderBottom: "1px solid #010101", paddingBottom: 8 }}>
        
        <strong><span style={{fontSize: "36px", color: "#1677ff"}}>SecureHR</span></strong>
          <Breadcrumb 
            items={breadItems}
          />
          <span style={{ marginLeft: "auto", width: 'auto' }}>
            {keycloak.tokenParsed?.preferred_username} ({role}){" "}
            <Button size="small" onClick={() => keycloak.logout({ redirectUri: window.location.origin })}>Sign out</Button>
          </span>
        
      </header>
      <Routes>
        <Route path="/" element={<EmployeeSearch />} />
        <Route path="/employees/new" element={role === "hr_admin" ? <NewEmployee /> : notAuthorized} />
        <Route path="/employees/:id" element={<EmployeeDetail role={role} />} />
        <Route path="/departments" element={<Departments />} />
        <Route path="/me" element={<Profile />} />
        <Route path="/audit" element={role === "hr_admin" ? <Audit /> : notAuthorized} />
        <Route path="/dashboard" element={role === "hr_admin" ? <Dashboard /> : notAuthorized} />
        <Route path="/monitoring" element={role === "hr_admin" ? <SearchSlo /> : notAuthorized} />
        <Route path="/team" element={role === "manager" ? <Team /> : notAuthorized} />
      </Routes>
    </div>
  );
}
