import type { ComponentType } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth/AuthContext";
import { Layout, pagePath } from "./components/Layout";
import { Loading, Notice, PageHeader } from "./components/ui";
import { AccountPage, ChangePasswordScreen } from "./pages/AccountPage";
import { AutomationPage } from "./pages/AutomationPage";
import { CommandCentrePage } from "./pages/CommandCentrePage";
import { DatabasePage } from "./pages/DatabasePage";
import { EmailsPage } from "./pages/EmailsPage";
import { MailPage } from "./pages/MailPage";
import { EmployeesPage } from "./pages/EmployeesPage";
import { EmployeeReportPage, ReportsPage } from "./pages/ReportsPage";
import { HomePage } from "./pages/HomePage";
import { InsightsPage } from "./pages/InsightsPage";
import { LoginPage, UnavailablePage } from "./pages/LoginPage";
import { PayrollDashboardPage } from "./pages/payroll/PayrollDashboardPage";
import { PayrollPolicyPage } from "./pages/payroll/PayrollPolicyPage";
import { PayrollRunPage } from "./pages/payroll/PayrollRunPage";
import { PayslipsPage } from "./pages/payroll/PayslipsPage";
import { SalaryMasterPage } from "./pages/payroll/SalaryMasterPage";
import { ExpensesPage, PayrollCheckPage, PayrollSalaryPage, TimesheetsPage } from "./pages/PocketReportsPages";
import { ApiModePage } from "./pages/ApiModePage";
import { ApiCoveragePage } from "./pages/ApiCoveragePage";
import { SalesAutomationPage, SalesEmailLogPage, SalesEmployeePage, SalesReportPage } from "./sales/more";
import { SalesCalibrationPage, SalesCasesPage, SalesMapPage } from "./sales/geo";
import { SalesPhotosPage } from "./sales/photos";
import { SalesDayPage, SalesMailPage, SalesOverview, SalesSettingsPage, SalesStaffPage, SalesUpload } from "./sales/pages";
import { SalesRoutingPage } from "./sales/routing";
import { SettingsPage } from "./pages/SettingsPage";
import { StaffManagementPage } from "./pages/StaffManagementPage";
import { SyncCentrePage } from "./pages/SyncCentrePage";
import { UploadPage } from "./pages/UploadPage";
import { UsersPage } from "./pages/UsersPage";
import { AuditLogPage } from "./pages/AuditLogPage";
import { PageUsePage } from "./pages/PageUsePage";
import { DataReportsPage } from "./pages/DataReportsPage";
import { AnalyticsPage } from "./pages/AnalyticsPage";

// Routes exist only for screens the API lists for this user; the API checks permissions on every call.
const SCREENS: Record<string, ComponentType> = {
  "command-centre": CommandCentrePage,
  home: HomePage,
  upload: UploadPage,
  insights: InsightsPage,
  mail: MailPage,
  emails: EmailsPage,
  employees: EmployeesPage,
  automation: AutomationPage,
  reports: ReportsPage,
  "employee-report": EmployeeReportPage,
  settings: SettingsPage,
  database: DatabasePage,
  "staff-management": StaffManagementPage,
  payroll: PayrollDashboardPage,
  "payroll-run": PayrollRunPage,
  "payroll-master": SalaryMasterPage,
  "payroll-payslips": PayslipsPage,
  "payroll-policy": PayrollPolicyPage,
  "payroll-salary": PayrollSalaryPage,
  "payroll-check": PayrollCheckPage,
  "api-mode": ApiCoveragePage,
  "api-mode-settings": ApiModePage,
  timesheets: TimesheetsPage,
  expenses: ExpensesPage,
  "sync-centre": SyncCentrePage,
  users: UsersPage,
  "audit-log": AuditLogPage,
  "page-use": PageUsePage,
  "data-reports": DataReportsPage,
  analytics: AnalyticsPage,
  sales: SalesOverview,
  "sales-upload": SalesUpload,
  "sales-day": SalesDayPage,
  "sales-mail": SalesMailPage,
  "sales-cases": SalesCasesPage,
  "sales-calibration": SalesCalibrationPage,
  "sales-photos": SalesPhotosPage,
  "sales-map": SalesMapPage,
  "sales-report": SalesReportPage,
  "sales-employee": SalesEmployeePage,
  "sales-emails": SalesEmailLogPage,
  "sales-automation": SalesAutomationPage,
  "sales-staff": SalesStaffPage,
  "sales-routing": SalesRoutingPage,
  "sales-settings": SalesSettingsPage,
};

function NotFoundPage() {
  return (
    <>
      <PageHeader title="Page not available" />
      <Notice kind="warn">This page does not exist or you do not have access to it.</Notice>
    </>
  );
}

export function App() {
  const { me, loading, needsSignIn, unavailable } = useAuth();

  if (loading) {
    return (
      <div className="splash">
        <Loading />
      </div>
    );
  }
  if (!me) {
    if (needsSignIn) return <LoginPage />;
    return <UnavailablePage message={unavailable ?? "The service is not reachable."} />;
  }
  if (me.must_change_password) return <ChangePasswordScreen />;   // bootstrap / reset: nothing else until changed

  const start = me.navigation.find((p) => p.slug === "command-centre") ?? me.navigation.find((p) => !p.hidden);
  const startPath = start ? pagePath(start) : "/account";

  return (
    <Routes>
      <Route index element={<Navigate to={startPath} replace />} />
      <Route path="modules" element={<Navigate to={startPath} replace />} />
      <Route element={<Layout />}>
        {me.navigation.map((page) => {
          const Screen = SCREENS[page.slug];
          return Screen ? <Route key={page.slug} path={pagePath(page)} element={<Screen />} /> : null;
        })}
        {me.auth_mode === "local" && <Route path="account" element={<AccountPage />} />}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
